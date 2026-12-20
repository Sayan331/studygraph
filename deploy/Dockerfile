# Dockerfile - the backend image: Python 3.12, the exact package versions from requirements.lock, and the embedding model
# already downloaded, so the first request never waits for a 66 MB download.
#
# Build (compose does this for you; the context is ../backend):
#   docker build -f deploy/Dockerfile --build-arg COMMIT=$(git rev-parse --short HEAD) backend
#
# Notes:
# - Debian bookworm, not Alpine: the ONNX runtime and numpy ship wheels for glibc, not for Alpine's musl.
# - The app runs as an ordinary user. No secrets are baked in: configuration arrives as environment variables at run time.
FROM python:3.12-slim-bookworm

ARG COMMIT=unknown
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/models \
    STUDYGRAPH_COMMIT=${COMMIT}

WORKDIR /app

# 1. Dependencies first, in their own layer: a code change does not reinstall 108 packages.
#    --no-deps because the lock file is complete; `pip check` then proves nothing is missing.
COPY requirements.lock .
RUN pip install --no-deps -r requirements.lock && pip check

# 2. The code and its configuration (see .dockerignore for what is left out).
COPY app ./app
COPY config ./config
COPY scripts ./scripts

# 3. Download the embedding model now, through the app's own embedder, so the model name comes from config/limits.yaml
#    and cannot drift from what the server uses. The model folder, and scripts/output (where the acceptance scripts write
#    their results), are owned by the app user.
RUN useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin app \
 && mkdir -p /opt/models /app/scripts/output \
 && python -c "from app.ingestion.embedder import FastEmbedder; v = FastEmbedder().embed_sync(['warm up']); print('model ready, vector size', len(v[0]))" \
 && chown -R app:app /opt/models /app/scripts/output

USER app
EXPOSE 8000

# One worker on purpose: the per-minute rate limits are counted in this process's memory.
# The proxy flags are given in compose.yaml, where the proxy's address is known.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
