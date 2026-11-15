# Contributing

Read [AGENTS.md](AGENTS.md) first — it holds the rules. This file is the how-to.

## Setup (Ubuntu 26.04)

```bash
sudo apt install -y git docker.io docker-compose-v2   # or Docker's own packages
curl -LsSf https://astral.sh/uv/install.sh | sh      # Python tooling
gh auth login                                        # GitHub CLI
git clone https://github.com/HEX-TEAM703/HEX703.git && cd HEX703
cp deploy/.env.example deploy/.env                   # non-secret settings; adjust sizing
deploy/init-secrets.sh                               # secrets, see docs/SECRETS.md
```

Then start the stack with [docs/runbook.md](docs/runbook.md).

## Daily flow

1. Pick an issue in **Todo** on the HEX703 board, assign yourself, set **In progress**.
2. `git switch -c feat/<issue#>-<slug>`
3. Make the smallest complete change, with tests.
4. Run what CI runs, from the repo root:
   ```bash
   uv sync                  # Python 3.12 venv with every workspace package and dev tool
   uv run ruff check        # lint
   uv run ruff format --check
   uv run pytest            # all tests under libs/ (connectors/ and services/ join as they appear)
   .github/scripts/no-arabic.sh   # no Arabic script outside locales/
   sudo docker run --rm -v "$PWD:/repo" -w /repo \
     ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f \
     git --redact --no-banner /repo   # secret scan, whole history
   ```
   CI (`.github/workflows/ci.yml`) runs exactly these on every PR and push to `main`.
5. Push and open a PR: fill the template, include `Closes #<issue#>`.
6. The owner reviews; fix comments in new commits; it is squash-merged.

## Parking work

Comment on the issue why it stops, set **Skipped**, unassign yourself. Anyone can pick it up later.
