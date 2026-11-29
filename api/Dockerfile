# The GKod API: FastAPI on uvicorn, plus the migrate and load commands.
FROM python:3.12.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

WORKDIR /app

# Only the pinned packages (no resolver extras), then a check that nothing they need is missing.
COPY requirements.txt .
RUN python -m pip install --no-deps -r requirements.txt && python -m pip check

# The search model (BAAI/bge-small-en-v1.5 for fastembed, about 64 MB), fetched at build time so the API needs no
# network for it and can run on a read-only filesystem.
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/fastembed')" \
    && chmod -R a+rX /opt/fastembed
ENV HF_HUB_OFFLINE=1

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin gkod

COPY gkod_api ./gkod_api
COPY migrations ./migrations

USER gkod
EXPOSE 8000

# 0.0.0.0 inside the container so the published port reaches it; docker-compose.yml publishes it on
# 127.0.0.1 only.
CMD ["uvicorn", "gkod_api.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
