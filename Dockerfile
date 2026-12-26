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
COPY warehouse/catalog /src/warehouse/catalog
COPY warehouse/sql /src/warehouse/sql
RUN uv sync --frozen --no-dev --no-editable
# PyArrow parts MIA never loads (ADR-0028): Flight, S3, C++ headers, sources and tests. Substrait stays because
# pyarrow's core extension links it. Debug symbols are not needed at runtime, so native libraries are stripped;
# both keep image:size under 600 MB. The final Parquet check fails the build if a needed library was removed.
RUN cd /app/.venv/lib/python3.13/site-packages/pyarrow \
 && rm -rf include src tests libarrow_flight.so* libarrow_python_flight.so* _flight.*.so \
      libarrow_s3.so* _s3fs.*.so _pyarrow_cpp_tests.*.so \
 && apt-get update && apt-get install -y --no-install-recommends binutils \
 && find /app/.venv -type f -regex '.*\.so\(\.[0-9]+\)*' -exec strip --strip-unneeded {} + \
 && cd / && /app/.venv/bin/python -c "import pyarrow as pa, pyarrow.compute, pyarrow.fs, pyarrow.parquet as pq; \
pq.write_table(pa.table({'a': [1]}), '/tmp/check.parquet', compression='zstd')" \
 && rm /tmp/check.parquet

# --- git (P8.02) -----------------------------------------------------------------------------------------
FROM python:3.13-slim AS git
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

# --- runtime -------------------------------------------------------------------------------------------
FROM python:3.13-slim AS runtime
LABEL org.opencontainers.image.title="MIA" \
      org.opencontainers.image.source="https://github.com/BubiApps-LTD/mia" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      io.modelcontextprotocol.server.name="io.github.BubiApps-LTD/mia"
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MIA_DATA_DIR=/data \
    MIA_PANEL_DIR=/app/panel
# git (P8.02): repo sync clones bound repositories into /data/repos over https (ADR-0019, S-11). Only the
# git binary and its https helper are copied from the git stage; their C libraries come from apt below. The
# Debian package would also pull perl and the manual (about 100 MB), which MIA's git commands never use.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates libcurl3t64-gnutls libexpat1 libpcre2-8-0 \
      zlib1g \
 && rm -rf /var/lib/apt/lists/*
COPY --from=git /usr/bin/git /usr/bin/git
COPY --from=git /usr/lib/git-core/git-remote-http /usr/lib/git-core/git-remote-http
RUN ln -s /usr/bin/git /usr/lib/git-core/git \
 && ln -s git-remote-http /usr/lib/git-core/git-remote-https \
 && git --version
RUN groupadd --system --gid 10001 mia \
 && useradd --system --uid 10001 --gid 10001 --home-dir /data --no-create-home --shell /usr/sbin/nologin mia \
 && mkdir -p /data /keys && chown 10001:10001 /data /keys && chmod 0700 /data /keys
COPY --from=backend /app/.venv /app/.venv
COPY --from=panel /src/panel/dist /app/panel
# P21.03 (J-33): the short client line `docker exec mia agent-header` runs the header helper; P24.95: through
# its light entry point (state and token store only), not the whole `mia` CLI, since a client runs it per connection
RUN printf '#!/bin/sh\nexec python -m mia.agent_header "$@"\n' > /usr/local/bin/agent-header \
 && chmod 0755 /usr/local/bin/agent-header
USER 10001:10001
WORKDIR /data
VOLUME ["/data"]
# /keys holds only the master key (P21.01). It is created above (0700, owner 10001) so a fresh named volume
# `-v mia-keys:/keys` inherits owner and mode, but it is deliberately no VOLUME: without a mount the app
# refuses to generate a key, so a key never lands silently in an anonymous volume lost with `docker rm`.
EXPOSE 8790
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(urllib.request.urlopen('http://127.0.0.1:8790/healthz', timeout=4).status != 200)"]
CMD ["uvicorn", "mia.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8790", "--no-server-header", "--no-proxy-headers"]
