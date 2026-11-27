# syntax=docker/dockerfile:1.7
#
# Multi-stage build:
#   builder  – compiles wheels for the project and all dependencies (has build tools)
#   runtime  – slim image with only the installed wheels, running as an unprivileged user
#
# The same image runs every eBuilder process; the compose service picks the command.

ARG PYTHON_VERSION=3.11

# ------------------------------------------------------------------ builder
FROM python:${PYTHON_VERSION}-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

# Dependency layer first: only invalidated when pyproject.toml changes.
COPY pyproject.toml README.md ./
RUN mkdir -p src/ebuilder && touch src/ebuilder/__init__.py \
 && pip wheel --wheel-dir /wheels .

# Project layer.
COPY src ./src
RUN pip wheel --no-deps --wheel-dir /wheels .

# ------------------------------------------------------------------ runtime
FROM python:${PYTHON_VERSION}-slim AS runtime

LABEL org.opencontainers.image.title="ebuilder" \
      org.opencontainers.image.description="Multi-tenant Telegram bot constructor" \
      org.opencontainers.image.source="https://github.com/shamshodbekdev/ebuilder"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

COPY --from=builder /wheels /wheels
RUN pip install --no-index --find-links=/wheels ebuilder \
 && rm -rf /wheels

WORKDIR /app
USER app

EXPOSE 8000

# Probe without curl (not present in slim images) to keep the attack surface small.
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).status == 200 else 1)"]

CMD ["ebuilder-api"]
