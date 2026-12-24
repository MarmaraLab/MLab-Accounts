# syntax=docker/dockerfile:1.7
# The PC server with the dashboard built in (ADRs 0006, 0009). Built from the repository root.
FROM node:26-slim AS dashboard
WORKDIR /src
COPY apps/dashboard/package.json apps/dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/dashboard/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.14 AS uv

FROM ubuntu:26.04 AS build
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 python3-dev gcc libkrb5-dev ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/mlab-pcs
ENV UV_PROJECT_ENVIRONMENT=/opt/mlab-pcs/venv UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
# The Kerberos libraries take minutes to compile: on their own, so that a change to our code doesn't redo it.
COPY apps/lab-pcs/server/pyproject.toml apps/lab-pcs/server/uv.lock apps/lab-pcs/server/README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/lab-pcs/server/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM ubuntu:26.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 libgssapi-krb5-2 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --no-create-home --home-dir /nonexistent mlab-pcs
COPY --from=build /opt/mlab-pcs/venv /opt/mlab-pcs/venv
COPY --from=dashboard /src/out /opt/mlab-pcs/dashboard
USER mlab-pcs
ENTRYPOINT ["/opt/mlab-pcs/venv/bin/mlab-pcs", "--env", "/nonexistent/.env"]
CMD ["serve"]
