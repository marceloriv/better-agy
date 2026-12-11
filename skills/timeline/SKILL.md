---
name: timeline
description: Use when inspecting, diffing, safely restoring, or pruning isolated workspace timeline snapshots captured during tool activity.
---

# Isolated Workspace Timeline

Manage workspace snapshots exclusively through `timeline_cli.py`. Never improvise raw `git --git-dir` commands, inline `python -c` object-store queries, or manual file deletions against timeline storage or the working tree.

## CLI Invocation

Resolve the script relative to this skill's directory (`skills/timeline/`):

- **Windows (primary):** `python ../../scripts/timeline_cli.py [--repo <path>] [--session <id>] <subcommand>`
- **Unix (macOS / Linux):** `python3 ../../scripts/timeline_cli.py [--repo <path>] [--session <id>] <subcommand>`

Never use bare script paths, backslashes, or plugin-root environment variable templates.

## Subcommands

| Subcommand | Purpose |
|------------|---------|
| `list [--limit N] [--json]` | List snapshots newest-first (default `--limit 20`) |
| `show <id>` | Inspect full JSON metadata for one snapshot |
| `diff <id> [--target working-tree or <other-id>]` | Show unified diff against current files or another snapshot |
| `restore <id> --dry-run` | Preview files to restore/delete without modifying disk (mandatory before `--apply`) |
| `restore <id> --apply` | Capture a `pre-restore-backup` snapshot and restore working tree safely |
| `prune [--days 14] [--keep 50]` | Apply retention cleanup across sessions for the repository |

## Mandatory Restore Safety Flow

1. Run `list` and `show <id>` or `diff <id>` to confirm the target snapshot.
2. Run `restore <id> --dry-run` first and inspect the planned updates, deletions, and preserved files.
3. Only after reviewing the dry-run output (and confirming destructive deletions if any), run `restore <id> --apply`.

## Storage and Safety Guarantees

- **Isolated `--git-dir`:** Snapshots live in a bare git store inside `PLUGIN_DATA` (or OS cache fallback under `timeline/<repo_hash>/`). The project's own `.git` history, staging index, and branches are never touched.
- **Excluded and preserved files:** `.gitignore` entries, secrets (`.env*`, `*.pem`, `*.key`), and symlinks are never captured and remain untouched during restore.
- **Reversible restores:** Every `restore --apply` automatically records a `pre-restore-backup` snapshot linked via `parent_id`, allowing you to branch forward or revert a restore.
- **Size cap:** Hook snapshots skip workspaces with more than 5,000 files or 50 MB in total; if `list` shows nothing, check `timeline.log` in the plugin data directory.
