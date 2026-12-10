# ---------------------------------------------------------------------------
# Stage 1: install Python deps + download browser binaries
# ---------------------------------------------------------------------------
FROM python:3.12-slim-bookworm AS builder

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev curl unzip \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir poetry==1.8.4

WORKDIR /app

COPY pyproject.toml poetry.lock* ./
RUN poetry config virtualenvs.create false \
    && poetry install --no-interaction --no-ansi --no-root --only main

# Upstream camoufox, downloaded directly: `camoufox fetch` would look in barbatus/camoufox first.
ARG CAMOUFOX_RELEASE=159.0-beta.43
RUN curl -fsSL -o /tmp/camoufox.zip \
        "https://github.com/daijro/camoufox/releases/download/v${CAMOUFOX_RELEASE}/camoufox-${CAMOUFOX_RELEASE}-lin.x86_64.zip" \
    && unzip -q /tmp/camoufox.zip -d /opt/camoufox \
    && rm /tmp/camoufox.zip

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
    PYTHONDONTWRITEBYTECODE=1 \
    CAMOUFOX_PATH=/opt/camoufox/camoufox-bin \
    CAMOUFOX_VERSION=159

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

# Browser binary, and the camoufox cache holding the uBO addon
COPY --from=builder /opt/camoufox /opt/camoufox
COPY --from=builder /root/.cache /root/.cache

# Copy application code
COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000"]
