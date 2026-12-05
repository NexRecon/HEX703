# Built from the repo root (deploy/docker-compose.yml, profile alerting): the service needs
# the uv workspace (root pyproject.toml, uv.lock, libs/hex_common). Only the files listed in
# Dockerfile.dockerignore reach the build; deploy/secrets never does.
FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# OpenSSL from Debian's security updates: the base image still carries 3.5.9 (#313).
# Remove when the pinned base itself has this version or newer.
RUN apt-get update && apt-get install -y --no-install-recommends --only-upgrade \
      openssl=3.5.10-1~deb13u1 libssl3t64=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /app
COPY . .
RUN uv sync --locked --no-dev --no-editable --package service-alerting
# HEX_UID (deploy/.env, `id -u` of the deploy user, #87) = the deploy user who owns deploy/secrets (files 600), so the mounted secrets are
# readable without widening their mode. /state: last event, alerts sent.
ARG HEX_UID=1000
# never root: HEX_UID=0 fails the build
RUN test "$HEX_UID" -gt 0 && useradd --uid "$HEX_UID" --create-home hex && mkdir /state && chown hex /state
USER hex
ENV PATH=/app/.venv/bin:$PATH ALERT_STATE_FILE=/state/alerting.json \
    ALERT_OUTBOX_FILE=/state/outbox.json ALERT_CODES_FILE=/state/codes.json MONITOR_HEALTH_FILE=/state/health.json HEX_LOCALES_DIR=/app/locales
# unhealthy when no pass was completed in time (#242); the monitor alerts on it
ENV HEARTBEAT_FILE=/state/heartbeat.json
LABEL hex703.heartbeat="on"
HEALTHCHECK --interval=30s --timeout=10s --retries=3 CMD ["python", "-m", "hex_common.heartbeat"]
CMD ["python", "-m", "service_alerting"]
