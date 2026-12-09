# Agent side of a per-session environment (PLAN §17). Two targets:
#   harness  the harness only; the env manager `docker exec`s runs into it
#   broker   harness + docker CLI client (no daemon); a service runs it with the host socket mounted
# hidden/, tests/, data/ and .env never enter the image (see .dockerignore).
#
#   docker build -f docker/agent.Dockerfile --target harness -t agentos/harness:dev .
#   docker build -f docker/agent.Dockerfile --target broker  -t agentos/broker:dev .
# Run shape: --read-only --tmpfs /tmp --tmpfs /work ; write output with --log-dir /work/runs
FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS base

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app \
    FASTEMBED_CACHE_PATH=/opt/fastembed

WORKDIR /app
# Runtime deps only, from the lock (no dev group); the project itself runs from /app via PYTHONPATH.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# simapp is copied whole: agentos imports simapp.config, simapp.state, simapp.verifier, and the
# docs (RAG corpus) and objectives live inside it. hidden/ is never copied.
COPY agentos ./agentos
COPY templates ./templates
COPY config ./config
COPY simapp ./simapp
# FactorySim: only what the agent may read (docs = RAG corpus, public objectives); never the engine or hidden/
COPY factorysim/docs ./factorysim/docs
COPY factorysim/objectives ./factorysim/objectives

# Offline retrieval: fetch bge-small into FASTEMBED_CACHE_PATH and prebuild the vector cache at
# /app/data/cache/embeddings (HybridDocs.CACHE_DIR is relative to the code root).
RUN python -c "from agentos.rag import HybridDocs; print(len(HybridDocs().search('refund policy')), len(HybridDocs('factorysim').search('throttle')))" \
 && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin agent \
 && chmod -R a+rX /opt/fastembed /app && mkdir -p /work && chown 10001:10001 /work \
 && find /app /opt/fastembed -name __pycache__ -prune -exec rm -rf {} +
ENV HF_HUB_OFFLINE=1

USER 10001:10001
CMD ["python", "-c", "import signal; signal.pause()"]

FROM base AS harness

FROM base AS broker
USER root
ARG DOCKER_CLI_VERSION=28.0.4
# sha256 of docker-28.0.4.tgz (x86_64); update both together
ARG DOCKER_CLI_SHA256=6b130fa5fb13516620d5ece0b63f63a495cede428bb2f9e24449022e9d72e0cb
ADD --checksum=sha256:${DOCKER_CLI_SHA256} https://download.docker.com/linux/static/stable/x86_64/docker-${DOCKER_CLI_VERSION}.tgz /tmp/docker.tgz
RUN tar -xzf /tmp/docker.tgz -C /usr/local/bin --strip-components=1 docker/docker \
 && rm /tmp/docker.tgz \
 && docker --version
USER 10001:10001
