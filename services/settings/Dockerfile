# Built from the repo root (deploy/docker-compose.yml, profile settings): the service needs the
# uv workspace (root pyproject.toml, uv.lock, libs/hex_common) and locales/ for its texts. Only
# the files listed in Dockerfile.dockerignore reach the build; deploy/secrets never does.
FROM ghcr.io/astral-sh/uv:0.13.7 AS uv

FROM python:3.12.15-slim-trixie
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /app
COPY . .
RUN uv sync --locked --no-dev --no-editable --package service-settings
# It holds no secret file; it runs as an unprivileged user like our other images (#87).
# /state holds the Upgrade check's snapshot (#167).
ARG HEX_UID=1000
# never root: HEX_UID=0 fails the build
RUN test "$HEX_UID" -gt 0 && useradd --uid "$HEX_UID" --create-home hex && mkdir /state && chown hex /state
USER hex
ENV PATH=/app/.venv/bin:$PATH HEX_LOCALES_DIR=/app/locales SETTINGS_HOST=0.0.0.0
EXPOSE 8090
CMD ["python", "-m", "service_settings"]
