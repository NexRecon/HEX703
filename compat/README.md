# compat — the upgrade guard

Lists every OpenCTI GraphQL operation our add-ons send and checks them against a release,
so an OpenCTI upgrade (D12) that renames or removes something we use fails here first.

- `manifest.json`: one entry per operation, with the file that sends it. Python queries are
  named by `module:attribute` so the check uses the real query; shell queries are copied in
  (a test fails when `deploy/retention.sh` sends one that is not listed). Add the entry in
  the PR that adds the call.
- `check.py`: reads the server's schema by introspection, validates each operation (types,
  fields, arguments, input fields, variable values) and runs the queries, so a filter key the
  server stopped accepting fails too. Mutations are validated, never run.
- `run-check.sh <version>`: starts a throwaway, empty OpenCTI at that version (low memory,
  port 18080, introspection on through `introspection.yml`), runs the check, removes it.
  Introspection stays off on dev and prod (OpenCTI's default).

```bash
compat/run-check.sh 7.261204.1                          # CI (Docker without sudo)
HEX_DOCKER="sudo docker" compat/run-check.sh 7.261204.1 # dev PC
```

Exit 0: every operation is fine. 1: the release breaks something (each failure is printed
with the server's message). 2: the schema could not be read.

CI (`.github/workflows/compat.yml`) runs it on the pinned release (`OPENCTI_VERSION` in
`deploy/.env.example`) and on the newest `opencti/platform` tag on Docker Hub: every Monday,
on demand, and on PRs that touch `compat/`, `libs/`, `connectors/`, `services/` or `deploy/`.
On a PR a break in the newest release is shown but does not block; bump the pin only when it passes.
