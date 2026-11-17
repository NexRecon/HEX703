# Built from the repo root (deploy/docker-compose.yml, profile reporting): the service needs
# the uv workspace (root pyproject.toml, uv.lock, libs/hex_common) and locales/ for its texts.
# Only the files listed in Dockerfile.dockerignore reach the build; deploy/secrets never does.
FROM debian:trixie-20261027-slim AS fonts
# Open fonts (OFL) for Latin and Arabic; only the four files the reports use are kept.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-core

FROM ghcr.io/astral-sh/uv:0.13.7 AS uv

FROM python:3.12.15-slim-trixie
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
