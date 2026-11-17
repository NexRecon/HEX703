# Built from the repo root (deploy/docker-compose.yml, profile report-links): the add-on needs
# the uv workspace (root pyproject.toml, uv.lock, libs/hex_common). Only the files listed in
# Dockerfile.dockerignore reach the build; deploy/secrets never does.
FROM ghcr.io/astral-sh/uv:0.13.7 AS uv

FROM python:3.12.15-slim-trixie
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /app
COPY . .
RUN uv sync --locked --no-dev --no-editable --package connector-report-links
# uid 1000 = the deploy user who owns deploy/secrets (files 600), so the mounted secrets are
# readable without widening their mode (#87 covers other uids). /state holds how far it got.
RUN useradd --uid 1000 --create-home hex && mkdir /state && chown hex /state
USER hex
ENV PATH=/app/.venv/bin:$PATH REPORT_LINKS_STATE_FILE=/state/report-links.json
CMD ["python", "-m", "connector_report_links"]
