# ---------------------------------------------------------------------------
# Stage 1: install Python deps + download browser binaries
# ---------------------------------------------------------------------------
FROM python:3.12-slim-bookworm AS builder

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CAMOUFOX_PATH=/opt/camoufox/camoufox-bin \
    CAMOUFOX_VERSION=146

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl unzip build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir poetry==1.8.4

WORKDIR /app

COPY pyproject.toml poetry.lock* ./
RUN poetry config virtualenvs.create false \
    && poetry install --no-interaction --no-ansi --no-root --only main

# Pre-download Camoufox browser binary
COPY scripts/patch_camoufox.py /tmp/patch_camoufox.py
RUN ARCH=$(dpkg --print-architecture | sed 's/amd64/x86_64/') \
    && mkdir -p /opt/camoufox \
    && curl -sL "https://github.com/barbatus/camoufox/releases/download/v146.0.1-alpha.25/camoufox-146.0.1-alpha.25-lin.${ARCH}.zip" -o /tmp/cf.zip \
    && unzip -qo /tmp/cf.zip -d /opt/camoufox \
    && rm /tmp/cf.zip \
    && python /tmp/patch_camoufox.py \
    && rm /tmp/patch_camoufox.py \
    && mkdir -p /root/.cache/camoufox/browsers/official \
    && ln -s /opt/camoufox /root/.cache/camoufox/browsers/official/146.0.1-alpha.25 \
    && touch /root/.cache/camoufox/.0.5_FLAG \
    && echo '{"version":"146.0.1","build":"alpha.25","prerelease":true}' > /opt/camoufox/version.json \
    && python -m camoufox sync 2>/dev/null || true \
    && python -m camoufox set official/prerelease/146.0.1-alpha.25 2>/dev/null || true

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
    CAMOUFOX_VERSION=146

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

# Copy browser binaries + cache
COPY --from=builder /opt/camoufox /opt/camoufox
COPY --from=builder /root/.cache /root/.cache

# Copy application code
COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000"]
