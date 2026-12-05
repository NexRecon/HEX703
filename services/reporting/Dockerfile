# Built from the repo root (deploy/docker-compose.yml, profile reporting): the service needs
# the uv workspace (root pyproject.toml, uv.lock, libs/hex_common) and locales/ for its texts.
# Only the files listed in Dockerfile.dockerignore reach the build; deploy/secrets never does.
FROM debian:trixie-20261027-slim@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4 AS fonts
# Open fonts (OFL) for Latin and Arabic; only the four files the reports use are kept.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-core

FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# OpenSSL from Debian's security updates: the base image still carries 3.5.9 (#313). Debian's
# newest, at least 3.5.10 (#321): an exact version vanishes from the archive with the next one.
# Remove when the pinned base itself has 3.5.10 or newer.
RUN apt-get update && apt-get install -y --no-install-recommends --only-upgrade \
      openssl libssl3t64 openssl-provider-legacy \
    && for p in openssl libssl3t64 openssl-provider-legacy; do \
         dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$p")" ge 3.5.10-1~deb13u1 \
           || { echo "$p is older than 3.5.10-1~deb13u1" >&2; exit 1; }; \
       done \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=fonts /usr/share/fonts/truetype/noto/NotoSans-Regular.ttf /usr/share/fonts/truetype/noto/NotoSans-Bold.ttf /usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf /usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf /usr/share/fonts/truetype/noto/
COPY --from=fonts /usr/share/doc/fonts-noto-core/copyright /usr/share/doc/fonts-noto-core/copyright
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /app
COPY . .
RUN uv sync --locked --no-dev --no-editable --package service-reporting
# HEX_UID (deploy/.env, `id -u` of the deploy user, #87) = the deploy user who owns deploy/secrets (files 600) and the reports folder (#87).
ARG HEX_UID=1000
# never root: HEX_UID=0 fails the build
RUN test "$HEX_UID" -gt 0 && useradd --uid "$HEX_UID" --create-home hex
USER hex
ENV PATH=/app/.venv/bin:$PATH HEX_LOCALES_DIR=/app/locales REPORT_DIR=/reports
ENTRYPOINT ["python", "-m", "service_reporting"]
