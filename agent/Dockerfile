# Everything builds and runs inside Docker: no Python is needed on the host.
# Pin the base image by digest for production builds:
#   docker buildx imagetools inspect python:3.12.16-slim-bookworm   ->  python:3.12.16-slim-bookworm@sha256:<digest>
ARG PY_IMAGE=python:3.12.16-slim-bookworm

FROM ${PY_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LANGSMITH_TRACING=false \
    LANGCHAIN_TRACING_V2=false \
    LANGCHAIN_TRACING=false \
    LANGSMITH_OTEL_ENABLED=false
WORKDIR /srv/agent
COPY requirements.txt ./
# Fully hash-locked (make lock). --no-deps: the lock is complete, so nothing unlocked can sneak in.
RUN pip install --require-hashes --no-deps -r requirements.txt

# ---------- test stage (dev deps; used by `make test-py` with the repo mounted so ../contracts is visible) ----------
FROM base AS test
COPY pyproject.toml ./
COPY app ./app
RUN pip install -e ".[dev]"
ENV AGENT_HMAC_SECRET=test-secret-test-secret-test-secret-000
CMD ["pytest", "-q"]

# ---------- runtime stage ----------
FROM base AS runtime
COPY app ./app
# Non-root user; the container runs with a read-only root filesystem (writable tmpfs at /tmp).
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app
# Named volume for the Google Places monthly counter; owned by the app user so a fresh volume is writable.
RUN mkdir -p /data/places && chown 10001:10001 /data/places
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-proxy-headers"]
