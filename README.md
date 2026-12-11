# Better Agy

Plugin for Antigravity CLI providing an adaptive statusline, a Gitmoji Conventional Commits workflow, a turn-end voice narrator, and isolated git timeline snapshots.

Built exclusively with the Python 3.10+ standard library (zero external runtime dependencies) for Windows, WSL2, Linux, and macOS.

## Requirements

- [Antigravity CLI](https://antigravity.google) (`agy`)
- Python 3.10+ (standard library only; `pytest` only for running the test suite)
- `git` on `PATH` (for `/timeline` snapshots and `/commit`)

## Installation

Install the plugin from GitHub:

```bash
agy plugin install https://github.com/marceloriv/better-agy
```

Or, from a local clone, run this from the repository root:

```bash
agy plugin install .
```

### Optional Statusline Setup

Install the statusline into `~/.gemini/antigravity-cli/settings.json` (writes a one-time backup of any existing `statusLine` entry to `settings_backup.json`):

```bash
python scripts/install_statusline.py --install
```

On macOS and Linux, use `python3` instead of `python`. Pass `--settings <path>` if your Antigravity CLI settings file lives in a non-default location.

If `scripts/pyrun.cmd` cannot automatically locate Python 3.10+ (for example due to a `WindowsApps` stub or virtualenv shim), save a validated interpreter override instead of editing `hooks.json`:

```bash
python scripts/install_statusline.py --set-python <python-cmd-or-path>
```

Check current statusline, data directory, backup, and Python override state:

```bash
python scripts/install_statusline.py --status
```

## Features

### Adaptive Statusline (`scripts/statusline.py`)

Renders a TrueColor status bar (`stack_with_default: true`) that adapts to terminal width across three tiers (`>= 110`, `80-109`, and `< 80` columns):

- **Git branch:** Reads `.git/HEAD` directly (including relative `gitdir:` worktrees) without spawning `git` subprocesses.
- **Context usage:** 8-block bar, percentage, and compact token ratio (`used/max`), shifting to amber at `>= 60%` and critical red with `!` above `85%`.
- **Active model quotas:** Displays `5h` (with reset countdown and `!` below `15%`) and `7d` remaining percentages from `stdin` or a non-blocking background `agy usage --json` cache (5-minute TTL; appends `~` when stale).
- **Narrator indicator:** Shows whether the turn-end narrator is currently `on` or `off`.

Supports `--dump-stdin` (or `BETTER_AGY_DEBUG_STDIN=1`) to write the latest `stdin` payload to `last_statusline_stdin.json` inside the data directory.

### Gitmoji Conventional Commits (`/commit`)

Guides staging and commit creation following Conventional Commits v1.0.0 with mandatory Unicode Gitmoji prefixes:

- Inspects staged/unstaged changes and the last 10 commits to match repository conventions.
- Guards against staging secrets or build artifacts (`.env*`, `*.pem`, `*.key`, `node_modules/`, `__pycache__/`, `.venv/`).
- Resolves commit scopes dynamically (`AGENTS.md`, `docs/AGENTS.md`, or `commitlint` config first, then recent `git log` / top-level modules, omitting scope for cross-cutting changes).
- Requires explicit confirmation before running `git add` and `git commit`, and never runs `git push`, `--no-verify`, or `--amend` on published history.

### Turn-End Voice Narrator (`/narrator`)

Opt-in (`off` by default) `Stop` hook that reads the latest `PLANNER_RESPONSE` from the session transcript, sanitizes markdown/code/URLs/paths to `<= 200` characters, enforces a 3-second cooldown, and speaks asynchronously using native OS TTS:

- **Windows / WSL2:** `powershell.exe` with `System.Speech`
- **macOS:** `say`
- **Linux:** `spd-say` or `espeak-ng`

Toggle or inspect state from `skills/narrator/` (or the repository root):

```bash
python scripts/narrator_toggle.py on
python scripts/narrator_toggle.py off
python scripts/narrator_toggle.py status
```

State and diagnostics are stored in the canonical data directory (`narrator_state.json`, `narrator_runtime.json`, `narrator.log`).

### Isolated Workspace Timeline (`/timeline`)

Captures automatic workspace snapshots on `PreToolUse`, `PostToolUse`, and `Stop` hooks (skipping read-only commands) inside an isolated bare `--git-dir` under `<data_dir>/timeline/<repo_hash>/repo.git`:

- **Zero `.git` pollution:** Never modifies the project's `.git` directory, index, or branches.
- **Safety filters:** Excludes `.git/`, `.gitignore` matches, secrets (`.env*`, `*.pem`, `*.key`), external symlinks, and files larger than 5 MB.
- **Size cap:** Hook snapshots skip workspaces with more than 5,000 files or 50 MB in total. The skip is logged once to `timeline.log` and rechecked every 10 minutes.
- **Retention:** Anchors snapshot `#0` before the first mutation and keeps up to 50 snapshots per session for 14 days by default.
- **Safe restore flow:** `restore --apply` captures a `pre-restore-backup` snapshot first so restores remain reversible.

Manage snapshots via `scripts/timeline_cli.py`:

```bash
python scripts/timeline_cli.py list [--limit 20] [--json]
python scripts/timeline_cli.py show <snapshot-id>
python scripts/timeline_cli.py diff <snapshot-id> [--target working-tree|<other-id>]
python scripts/timeline_cli.py restore <snapshot-id> --dry-run
python scripts/timeline_cli.py restore <snapshot-id> --apply
python scripts/timeline_cli.py prune [--days 14] [--keep 50]
```

## Configuration and Data Directory

All mutable runtime state (`python_path`, `settings_backup.json`, `usage_cache.json`, `narrator_*`, and `timeline/`) lives outside the plugin directory in the canonical data directory resolved in this order:

1. `BETTER_AGY_DATA_DIR` (if set)
2. `PLUGIN_DATA` (injected by Antigravity CLI hooks; also saves a pointer in the OS cache so manual CLI runs share the same directory)
3. OS cache directory (`%LOCALAPPDATA%/better-agy` on Windows, `$XDG_CACHE_HOME/better-agy` or `~/.cache/better-agy` on Unix)

### Environment Variables

| Variable | Effect |
|----------|--------|
| `BETTER_AGY_PYTHON` | Explicit Python `>= 3.10` executable path used by `scripts/pyrun.cmd` |
| `BETTER_AGY_DATA_DIR` | Override canonical data directory for all scripts |
| `BETTER_AGY_ASCII` | Set to `1`, `true`, or `yes` to render ASCII bars and separators in statusline |
| `BETTER_AGY_DEBUG_STDIN` | Set to `1`, `true`, or `yes` to dump raw statusline `stdin` JSON |
| `NO_COLOR` | Disable ANSI TrueColor escape codes in statusline output |

## Reversibility and Uninstall

Disable the plugin in Antigravity CLI:

```bash
agy plugin disable better-agy
```

Restore your original `statusLine` configuration from `settings_backup.json`:

```bash
python scripts/install_statusline.py --uninstall
```

## Repository Layout

```text
plugin.json       # Antigravity plugin manifest
hooks.json        # PreToolUse, PostToolUse, and Stop hook definitions
scripts/          # Polyglot launcher (pyrun.cmd) and Python standard-library scripts
skills/           # /commit, /narrator, and /timeline skill definitions
tests/            # Pytest suite mirroring scripts and manifest rules
docs/             # Design records and plans (repository conventions live in the root AGENTS.md)
```

## Contributing and Verification

See the root `AGENTS.md` for architecture notes, Python standard-library constraints, commit formatting rules, and QA standards.

Run the test suite and plugin validation from the repository root (`agy plugin validate` reports one expected warning: the root `AGENTS.md` is contributor documentation and is never loaded as a plugin rule):

```bash
python -m pytest -v
agy plugin validate .
```
