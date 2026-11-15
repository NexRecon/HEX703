# AGENTS.md — rules for everyone working on HEX703

These rules apply to every human and every AI agent (Claude Code, Codex, Cursor, …).
If a rule and a request conflict, stop and ask the repo owner. Do not work around a rule.

## 1. What this repo is

HEX703 is the company's private threat-intelligence platform.
**Official OpenCTI is the core, run unmodified. Everything we write is an add-on around it.**
Read `docs/ARCHITECTURE.md` (the map) and `docs/DECISIONS.md` (why) before your first change.

## 2. Hard rules (a PR that breaks one is not merged)

1. **Never modify OpenCTI.** No fork, no patched image, no file copied out of the OpenCTI
   repo and edited. Extend only through the official API, the connector SDK (`pycti`),
   and OpenCTI's own settings. If something seems impossible without a core change,
   open an issue labelled `needs-decision` and stop.
2. **Community Edition only.** Do not enable or depend on OpenCTI Enterprise Edition
   features (they use a separate commercial license) unless `docs/DECISIONS.md` says so.
3. **Private by default.** This repo, its data and its deployment stay inside the company.
   Never paste code, logs, indicators or data into public services, issues or gists.
4. **No secrets in git.** Each secret is its own gitignored file under `deploy/secrets/`,
   listed in `docs/SECRETS.md`; code reads `<NAME>_FILE` and refuses a placeholder (D11).
   `.env` (non-secret settings) is gitignored too; `.env.example` holds placeholders only.
   Real secrets are filled in by hand and never pass through chat, issues or PRs.
   A committed secret is an incident: tell the owner.
5. **No data in git.** No leak records, indicators, samples or dumps — real or fake.
   Dev uses the real stores; tests build the small records they need in code.
6. **English in code.** Identifiers, comments, logs, commits, docs: English.
   Text a user sees goes through `t("key")` with entries in `locales/en.json` and
   `locales/ar.json`. CI fails on Arabic script outside `locales/`.
7. **Ubuntu only.** No PowerShell, no Windows paths, no WSL instructions.
   Commands in docs are bash and run from the repo root.
8. **Pin everything.** Docker images by version (OpenCTI on the exact release pinned in
   `deploy/.env`, D12), Python dependencies by exact version. Never `:latest`.

## 3. How to change things

- **One issue → one branch → one PR.** No issue, no work. Branch: `<type>/<issue#>-<slug>`,
  e.g. `feat/12-leakradar-connector`. Types: `feat fix docs chore refactor test ci`.
- **Stay in your lane.** Each top-level folder is a lane (table in `docs/ARCHITECTURE.md`).
  A PR touches one lane plus its tests. Cross-lane changes need an issue that says so.
- **Smallest complete change.** Reuse what exists (house code, then stdlib, then an
  installed dependency) before writing new code. No speculative options, abstractions
  or "for later" code. Delete dead code you make dead.
- **Tests with logic.** New behaviour (a branch, a parser, a connector mapping, anything
  touching money, secrets or redaction) ships with a test that fails without the change.
- **Conventional commits:** `feat(connector-leakradar): skip records already sent (#12)`.
- **Squash merge** into `main`. `main` is always deployable; CI must be green.
- **Review:** `/hexchecker` reviews and merges PRs for the owner (§5). A PR that fails any
  check stays open with a comment listing what to fix. PRs that change `AGENTS.md`,
  `CLAUDE.md` or `/hexchecker` itself are merged by the owner only.

## 4. Definition of done

A mission is done when: the PR is merged, CI is green, the docs it changes are updated in
the same PR, and its issue is closed with status **Done** on the board.

## 5. The tracker

Every mission is a GitHub issue on the **HEX703** project board with one status:
**Todo → In progress → Done**, or **Skipped** (with a one-line reason in the issue).
- Starting: assign yourself, set **In progress**, then create the branch.
- Blocked or parked: comment why, set **Skipped**, unassign.
- Finished: the PR says `Closes #<n>`; when it is merged, set **Done**.

Update the board with one command (humans and agents alike):

```bash
.github/scripts/board.sh <issue#> "In progress"   # or Todo | Done | Skipped
```

**Agents must update the board at every status change** — when they start an issue,
park it, or finish it — without being asked. A task without an issue gets one first
(`gh issue create`, then `board.sh <n> "In progress"`).

**Agents run `/hexchecker` themselves** as soon as their PR is ready — no human step.
It merges what passes and sets the issue to **Done**; if it blocks the PR, the agent fixes
it and runs it again (at most 3 rounds), then moves on to the next issue.

## 6. Agent-specific rules

- Read this file, `docs/ARCHITECTURE.md` and the issue before editing anything.
- Ask before anything hard to undo or visible outside the machine: force-push,
  deleting branches/files you did not create, publishing, sending data anywhere.
- Report results as they are: failing tests, skipped steps and unverified claims are
  stated plainly in the PR description.
- Never commit as someone else. Use the git identity of the human you work for.
