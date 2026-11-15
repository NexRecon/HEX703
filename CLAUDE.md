@AGENTS.md

## Claude Code notes

- The rules above are the source of truth; this file only adds Claude-specific notes.
- Shared, team-wide Claude settings go in `.claude/settings.json` (committed).
  Personal settings go in `.claude/settings.local.json` (gitignored).
- Update the board at every status change (`AGENTS.md` §5) without being asked.
- `/hexchecker` (`.claude/skills/hexchecker/`) checks open PRs and issues, reports, and
  merges what passes after the person running it confirms.
- Before a commit, run the checks CI runs (see `CONTRIBUTING.md`) and say in the PR
  what you ran and what you could not run.
