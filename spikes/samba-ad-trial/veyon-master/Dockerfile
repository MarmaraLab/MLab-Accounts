# syntax=docker/dockerfile:1.7
# Veyon Master for trying the lab PCs from a Linux desktop, from Veyon's own Ubuntu package (the
# Arch package lags behind). Its keys and rooms live in Docker volumes; see run.sh.
FROM ubuntu:26.04
ADD --checksum=sha256:9db9789299a6aa9d166e6d231e40dc424389ac3c265b045c1d90bb66781a4e11 \
    https://github.com/veyon/veyon/releases/download/v4.11.7/veyon_4.11.7.0-ubuntu.26.04_amd64.deb /tmp/veyon.deb
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends /tmp/veyon.deb fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/* /tmp/veyon.deb
ENV LANG=C.UTF-8
