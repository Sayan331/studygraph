








FROM python:3.12-slim-bookworm

ARG COMMIT=unknown
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/models \
    STUDYGRAPH_COMMIT=${COMMIT}

WORKDIR /app



COPY requirements.lock .
RUN pip install --no-deps -r requirements.lock && pip check


COPY app ./app
COPY config ./config
COPY scripts ./scripts




RUN useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin app \
 && mkdir -p /opt/models /app/scripts/output \
 && python -c "from app.ingestion.embedder import FastEmbedder; v = FastEmbedder().embed_sync(['warm up']); print('model ready, vector size', len(v[0]))" \
 && chown -R app:app /opt/models /app/scripts/output

USER app
EXPOSE 8000

# One worker shares in-memory rate limits.

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
