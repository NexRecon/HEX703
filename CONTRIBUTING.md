# Contributing

Read [AGENTS.md](AGENTS.md) first: it holds the rules. New here? [docs/START-HERE.md](docs/START-HERE.md)
has the current state and what to work on. This file is the how-to.

## Setup (Ubuntu 26.04)

```bash
sudo apt install -y git gh jq curl docker.io docker-compose-v2   # or Docker's own packages
sudo apt install -y fonts-noto-core                  # the PDF tests need these fonts
curl -LsSf https://astral.sh/uv/install.sh | sh      # Python tooling
. "$HOME/.local/bin/env"                             # puts uv on PATH in this shell
gh auth login -s project                             # GitHub CLI; board.sh needs the project scope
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
   uv run pytest            # all tests: libs, connectors, services, compat
   .github/scripts/no-arabic.sh   # no Arabic script outside locales/
   sudo docker run --rm -v "$PWD:/repo" -w /repo \
     ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f \
     git --redact --no-banner /repo   # secret scan, whole history
   ```
   CI (`.github/workflows/ci.yml`) runs these, the `deploy/test-*.sh` scripts and a compose check on
   every PR and push to `main`; `compat.yml` checks OpenCTI's API weekly and on PRs that touch its paths.
   `checks.yml` builds and starts every add-on image (`.github/scripts/test-images.sh`), runs shellcheck
   on the shell scripts and checks that `pycti` equals `OPENCTI_VERSION`; `scan.yml` looks for known
   vulnerabilities in `uv.lock` and the images weekly and on demand (Actions > scan > Run workflow).
   Images: a third-party image or Dockerfile base is pinned by version **and** digest
   (`redis:8.10.3@sha256:…`, #249). When you change its version, take the new digest with
   `sudo docker pull <image>:<version>` and `sudo docker image inspect -f '{{index .RepoDigests 0}}' <image>:<version>`.
   OpenCTI's own images stay on `${OPENCTI_VERSION}` only: the one-click update changes that tag.
   CI fails a new version that keeps the old digest, and an image without one
   (`.github/scripts/image-digests.sh`, #317): Docker would keep running the old build.
5. Push and open a PR: fill the template, include `Closes #<issue#>`.
6. `/hexchecker` reviews and squash-merges what passes (AGENTS.md §5); fix its comments in new commits.

## Parking work

Comment on the issue why it stops, set **Skipped**, unassign yourself. Anyone can pick it up later.
