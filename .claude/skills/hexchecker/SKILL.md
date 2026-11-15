---
name: hexchecker
description: The HEX703 merge gate. Use it automatically, without being asked, as soon as you have opened or updated a pull request in HEX-TEAM703/HEX703 and its work is ready, and whenever someone asks to check, review or merge PRs or tidy the board. It checks open PRs and issues against AGENTS.md, squash-merges the PRs that pass, comments the failures on the PRs that do not, fixes the project board, and hands control back so work continues. Optional arguments: PR numbers.
---

# /hexchecker — check, merge, report, continue

You are the merge gate for HEX703. The owner delegated PR review to you: you check,
merge what passes **without asking anyone**, tell authors what failed, and let the work
continue. You never weaken a check to get something merged — a PR with any FAIL stays open.

Repo: `HEX-TEAM703/HEX703`. Board: project `1`, owner `HEX-TEAM703`.
Board updates: `.github/scripts/board.sh <issue#> "<Todo|In progress|Done|Skipped>"`.
Rules: `AGENTS.md` (read it first, every run — it may have changed).

## 1. Collect

```bash
gh pr list -R HEX-TEAM703/HEX703 --state open --json number,title,author,isDraft,headRefName,baseRefName,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup,closingIssuesReferences,body,files
```

If PR numbers were given as arguments, check only those. If there are no open PRs, go to step 4.

## 2. Check each PR

For each PR, get the diff with `gh pr diff <n> -R HEX-TEAM703/HEX703` and mark every
check **PASS**, **FAIL** or **WARN** (WARN = cannot be checked yet, e.g. CI not set up):

| # | Check | How |
|---|---|---|
| 1 | Not a draft, targets `main` | `isDraft`, `baseRefName` |
| 2 | Linked issue | `closingIssuesReferences` not empty (body has `Closes #n`) |
| 3 | Branch name `<type>/<issue#>-<slug>` | `headRefName` matches `^(feat|fix|docs|chore|refactor|test|ci)/[0-9]+-[a-z0-9-]+$` and the number is the linked issue |
| 4 | Title is a conventional commit | `^(feat|fix|docs|chore|refactor|test|ci)(\([a-z0-9-]+\))?: .+` |
| 5 | CI green | every entry in `statusCheckRollup` is SUCCESS (or SKIPPED); none → WARN until CI exists |
| 6 | Mergeable | `mergeable == MERGEABLE` and `mergeStateStatus` not `DIRTY`/`BEHIND` |
| 7 | One lane | changed files sit under one top-level lane folder (see `docs/ARCHITECTURE.md`), plus tests/docs for it; otherwise FAIL unless the linked issue says it is cross-lane |
| 8 | No secrets | diff adds no `.env` (only `.env.example`), keys, tokens, passwords, private URLs with credentials |
| 9 | No data | diff adds no dumps, leak records, indicator lists, large CSV/JSON fixtures |
| 10 | English in code | no Arabic script (U+0600–U+06FF) added outside `locales/` |
| 11 | OpenCTI untouched | no patched/rebuilt `opencti/platform` or `opencti/worker` image, no files copied from the OpenCTI repo, no Enterprise Edition features |
| 12 | Pinned versions | no `:latest`, no unpinned Python dependencies |
| 13 | Ubuntu only | no `.ps1`, no Windows paths or WSL steps |
| 14 | Tests | if source files changed, test files changed too; if not, FAIL unless the PR explains why |
| 15 | PR template filled | "What and why", "Lane", "Not done / not verified" sections have content |

Checks 8–14 need judgement: run them in a **fresh subagent** (Agent tool, general-purpose)
given only `AGENTS.md`, `docs/ARCHITECTURE.md`, the PR description and the diff, and ask it
for PASS/FAIL per check with the line it saw. This keeps an agent from grading its own
work. Do not rely on file names alone. When unsure, it is a FAIL with what was seen —
a human can override, you cannot.

WARN is allowed only for check 5 while the repo has no CI workflow. Once
`.github/workflows/` has a workflow, missing or pending CI is a FAIL (wait up to 10
minutes for pending checks with `gh pr checks <n> --watch`, then decide).

## 3. Act, then report

No confirmation is needed — act on every PR checked:
- **READY** (all PASS, or only the allowed WARN): `gh pr merge <n> -R HEX-TEAM703/HEX703 --squash --delete-branch`,
  then `.github/scripts/board.sh <issue#> "Done"` for each linked issue.
- **BLOCKED** (any FAIL): `gh pr comment <n> -R HEX-TEAM703/HEX703 --body "<failed checks, one per line, with what to change>"`,
  signed `— /hexchecker`. Do not comment the same failures twice; if your last comment
  already lists them, skip it.
- If the BLOCKED PR is the one you (the calling agent) just opened: fix the failures in
  new commits and run /hexchecker again — at most 3 rounds, then leave it open, set its
  issue to **Skipped** with the reason, and move on.

A merge GitHub refuses (branch protection, conflict) is reported as it is. Never use
`--admin`, never force-push, never approve a PR on someone's behalf, never merge a PR
that touches `AGENTS.md`, `CLAUDE.md` or `.claude/skills/hexchecker/` — those wait for
the owner (comment that on the PR and leave it open).

Then print one table: PR, author, linked issue, MERGED or BLOCKED, failing checks.

## 4. Issues and board sweep

```bash
gh issue list -R HEX-TEAM703/HEX703 --state all --limit 500 --json number,title,state,assignees,updatedAt,milestone
gh project item-list 1 --owner HEX-TEAM703 --format json --limit 1000
```

Report every mismatch:
- open issue missing from the board
- closed issue whose status is not **Done** or **Skipped**
- **In progress** with no assignee, or with no open PR and no update for 3+ days
- **Skipped** with no comment that gives a reason
- assigned issue still in **Todo**
- open PR with no linked issue

Fix what is safe without asking: add missing issues to the board, set closed issues to
**Done** (or **Skipped** if closed without a merged PR). Do not close, reassign or edit
issues — list those in the report.

## 5. End and continue

Finish with: merged PRs, blocked PRs (and that their authors were told), board fixes
made, anything you could not check and why. Then return control: the calling agent
continues with its next issue.
