# syntax=docker/dockerfile:1
# SPDX-License-Identifier: AGPL-3.0-only
# MIA single image (ADR-0005, U-06): the panel is built to static files, the backend into a virtualenv,
# and both are copied into a slim runtime that runs as user 10001 (S-07). Deployment: docs/operations/deployment.md.

# --- panel: static SPA build ---------------------------------------------------------------------------
FROM node:22-slim AS panel
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
WORKDIR /src/panel
COPY panel/package.json panel/pnpm-lock.yaml ./
RUN corepack enable && pnpm install --frozen-lockfile
COPY panel/ ./
RUN pnpm build

# --- backend: locked dependencies into /app/.venv -----------------------------------------------------
FROM python:3.13-slim AS backend
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/mia ./mia
COPY backend/migrations ./migrations
RUN uv sync --frozen --no-dev --no-editable
# Debug symbols are not needed at runtime; stripping native extensions keeps image:size under 400 MB.
RUN apt-get update && apt-get install -y --no-install-recommends binutils \
 && find /app/.venv -name '*.so' -exec strip --strip-unneeded {} +

# --- runtime -------------------------------------------------------------------------------------------
FROM python:3.13-slim AS runtime
LABEL org.opencontainers.image.title="MIA" \
      org.opencontainers.image.source="https://github.com/BubiApps-LTD/mia" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MIA_DATA_DIR=/data \
    MIA_PANEL_DIR=/app/panel
RUN groupadd --system --gid 10001 mia \
 && useradd --system --uid 10001 --gid 10001 --home-dir /data --no-create-home --shell /usr/sbin/nologin mia \
 && mkdir -p /data && chown 10001:10001 /data && chmod 0700 /data
COPY --from=backend /app/.venv /app/.venv
COPY --from=panel /src/panel/dist /app/panel
USER 10001:10001
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8790
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8790/healthz', timeout=4).status != 200)"]
CMD ["uvicorn", "mia.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8790", "--no-server-header"]
