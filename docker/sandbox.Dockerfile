# Sandbox for generated MCP tools (PLAN §14.2). Started only by the Sandbox Broker, always with the
# fixed profile: --read-only --tmpfs /tmp:size=32m --cap-drop ALL --security-opt no-new-privileges
# --memory 256m --cpus 0.5 --pids-limit 64, on the session's internal sim network, with the tool
# package mounted read-only at /tool. Nothing from the repo is copied in except the locked deps.
#
#   docker build -f docker/sandbox.Dockerfile -t agentos/sandbox:dev .
FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY docker/sandbox-requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt \
 && pip uninstall -y pip setuptools wheel \
 && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin sandbox

WORKDIR /tool
USER 10001:10001
CMD ["python", "/tool/server.py"]
