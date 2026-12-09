# FactorySim simulated application (public API :8000, admin API :9000).
# Only factorysim/ is copied: hidden/ (verifiers, reference solutions) never enters this image.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY factorysim ./factorysim
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 sim
USER sim

EXPOSE 8000 9000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

ENTRYPOINT ["factorysim"]
CMD ["serve", "--host", "0.0.0.0"]
