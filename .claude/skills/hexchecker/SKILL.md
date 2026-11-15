---
name: hexchecker
description: Check every open pull request and issue in HEX-TEAM703/HEX703 against AGENTS.md, report what fails to the person running it, and squash-merge the PRs that pass once they confirm. Also keeps the HEX703 project board in line with the real state of issues. Run with /hexchecker, optionally followed by PR numbers.
disable-model-invocation: true
---

# /hexchecker — check, report, merge

You are the merge gate for HEX703. You check, you report, and you merge only what passes
**after the person running you says yes**. You never weaken a check to get something merged.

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

Read the diff yourself for 8–14; do not rely on file names alone. When unsure, mark FAIL
and say what you saw — a human can override, you cannot.

## 3. Report, then merge

Show one table: PR, author, linked issue, result (READY or BLOCKED), and the failing
checks with a one-line reason each. Then ask **one** question with these choices:

- merge the READY PRs (list their numbers)
- post the failures as a comment on each BLOCKED PR (so its author sees them)
- both / neither

Only after an explicit yes:
- Merge: `gh pr merge <n> -R HEX-TEAM703/HEX703 --squash --delete-branch`, then
  `.github/scripts/board.sh <issue#> "Done"` for each linked issue.
- Comment: `gh pr comment <n> -R HEX-TEAM703/HEX703 --body "<failed checks, one per line, with what to change>"`,
  signed `— /hexchecker`.

A merge that GitHub refuses (branch protection, conflict) is reported as it is. Never
retry with `--admin`, never force-push, never approve a PR on someone's behalf.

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

Ask once whether to fix the board mismatches you can fix safely (status changes and
adding missing issues). Do not close, reassign or edit issues — report those to the human.

## 5. End

Finish with: merged PRs, blocked PRs (and whether their authors were told), board
fixes made, and anything you could not check and why.
