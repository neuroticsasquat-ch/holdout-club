# syntax=docker/dockerfile:1

# Three stages: `base` holds the runtime install, `dev` adds the dev group for local work
# (docker-compose.yml targets it), and `prod` is last, so an untargeted build (Coolify, and
# CI's image check) produces the production image.

FROM python:3.13-slim AS base

# An exact uv, so a rebuild resolves and installs the same way; Dependabot doesn't track it.
COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /uvx /bin/

# The venv lives outside /app, so the dev container's bind mount of the repo doesn't hide it.
# Build against the base image's interpreter; never download one.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-project

EXPOSE 8000

# The slim image has no curl; the probe uses the interpreter it already has.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]


FROM base AS dev

# Dev keeps root: `task deps:*` runs uv against /opt/venv and writes pyproject.toml and uv.lock
# back through docker-compose.yml's bind mount of the checkout.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --group dev --no-install-project

# Traefik terminates TLS in front of it, as Coolify's proxy does in production.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "app", "--proxy-headers", "--forwarded-allow-ips", "*"]


FROM base AS prod

COPY app ./app

# Not root (the shared CI image check requires it). /data is the SQLite volume's mount point;
# creating it owned by the user makes a fresh named volume writable.
RUN useradd --create-home --uid 1000 app && mkdir -p /data && chown app /data
USER app
VOLUME ["/data"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
