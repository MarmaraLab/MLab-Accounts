# syntax=docker/dockerfile:1.7
# The domain controller (ADR 0011), and the registry, which shares its image, data and home
# folders: making a home folder runs Samba's own ntacl and xfs_quota against the DC's files.
# Built from the repository root (deploy/compose.yml); .dockerignore keeps data and secrets out.
FROM ubuntu:26.04 AS dc
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      samba samba-ad-dc samba-ad-provision winbind krb5-user smbclient ldb-tools acl attr xfsprogs \
      chrony bind9-dnsutils tdb-tools \
 && rm -rf /var/lib/apt/lists/*
COPY --chmod=755 deploy/images/dc/entrypoint.sh /usr/local/sbin/mlab-dc
COPY --chmod=755 deploy/images/dc/domain.py /usr/local/sbin/mlab-domain
ENTRYPOINT ["/usr/local/sbin/mlab-dc"]

FROM ghcr.io/astral-sh/uv:0.14 AS uv

FROM dc AS registry
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/mlab-registry
COPY registry/pyproject.toml registry/uv.lock registry/README.md ./
COPY registry/src ./src
# Samba already brings the system's python3; the registry's packages go into a venv beside it.
ENV UV_PROJECT_ENVIRONMENT=/opt/mlab-registry/venv UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
RUN uv sync --frozen --no-dev --no-editable && rm -rf /root/.cache
COPY --chmod=755 deploy/images/dc/registry-start.sh /usr/local/sbin/mlab-registry-start
ENTRYPOINT ["/usr/local/sbin/mlab-registry-start"]
CMD ["serve"]
