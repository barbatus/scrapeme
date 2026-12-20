# ---------------------------------------------------------------------------
# Stage 0: build foxbridge — our fork of the CDP-to-Juggler bridge, pinned to a
# commit. Its own stage so bumping it does not rebuild the Python layers.
# To change it: work in a clone of the fork, push, and bump FOXBRIDGE_REF.
# ---------------------------------------------------------------------------
FROM golang:1.26-bookworm AS foxbridge

ARG FOXBRIDGE_REPO=https://github.com/barbatus/foxbridge.git
ARG FOXBRIDGE_REF=e8f056313fa94571c10d50e911443b572b1db982
RUN git init -q /src && cd /src \
    && git fetch -q --depth 1 ${FOXBRIDGE_REPO} ${FOXBRIDGE_REF} \
    && git checkout -q FETCH_HEAD \
    && CGO_ENABLED=0 go build -o /foxbridge ./cmd/foxbridge

# ---------------------------------------------------------------------------
# Stage 1: install Python deps + download browser binaries
# ---------------------------------------------------------------------------
FROM python:3.12-slim-bookworm AS builder

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir poetry==1.8.4

WORKDIR /app

COPY pyproject.toml poetry.lock* ./
RUN poetry config virtualenvs.create false \
    && poetry install --no-interaction --no-ansi --no-root --only main

ARG CAMOUFOX_RELEASE=159.0-beta.43
RUN yes | python -m camoufox fetch official/${CAMOUFOX_RELEASE} \
    && python -c "from camoufox.pkgman import installed_verstr; v = installed_verstr(); print('camoufox installed:', v); assert v == '${CAMOUFOX_RELEASE}'"

# UBO addon
RUN python -c "from camoufox.addons import maybe_download_addons, DefaultAddons; maybe_download_addons(list(DefaultAddons))"

# hrequests CGO library
RUN python -c "\
from pathlib import Path; \
p = Path('/usr/local/lib/python3.12/site-packages/hrequests/bin'); \
[f.unlink() for f in p.glob('hrequests-cgo-*')]" 2>/dev/null || true
RUN python -c "import hrequests; hrequests.firefox.Session()" 2>/dev/null || true

# ---------------------------------------------------------------------------
# Stage 2: slim runtime image
# ---------------------------------------------------------------------------
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Runtime-only system libs (no build-essential, no curl, no unzip)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    xvfb \
    libglib2.0-0 libgtk-3-0 libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 \
    libcups2 libdrm2 libdbus-1-3 libxcb1 libxkbcommon0 libx11-6 \
    libxcomposite1 libxdamage1 libxext6 libxfixes3 libxrandr2 libgbm1 \
    libpango-1.0-0 libcairo2 libasound2 libatspi2.0-0 \
    fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy installed Python packages from builder
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy browser binary + camoufox cache (multiversion store)
COPY --from=builder /root/.cache /root/.cache

# Copy foxbridge binary (CDP-to-Juggler bridge for Camoufox session API)
COPY --from=foxbridge /foxbridge /usr/local/bin/foxbridge

# Copy application code
COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000"]
