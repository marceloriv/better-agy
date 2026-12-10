# Better Agy

Plugin for Antigravity CLI providing an adaptive statusline, a Gitmoji Conventional Commits workflow, a turn-end voice narrator, and isolated git timeline snapshots.

## Features

- **Adaptive statusline (`scripts/statusline.py`):** Displays directory, active git branch, token usage bar, model, and quota/usage status across compact and wide terminal widths.
- **Commit skill (`/commit`):** Enforces Conventional Commits v1.0.0 with mandatory Gitmoji prefixes, secret/artifact checks, dynamic scope discovery, and explicit staging/commit confirmations.
- **Turn-end narrator (`/narrator`):** Opt-in (`off` by default) `Stop` hook that sanitizes the latest planner response to `<= 200` characters with a 3-second cooldown and speaks it via native OS TTS.
- **Isolated timeline (`/timeline`):** Captures workspace snapshots on `PreToolUse`, `PostToolUse`, and `Stop` into an isolated `--git-dir` store inside `PLUGIN_DATA` (or OS cache) without touching project `.git` or secrets.

## Installation

Install the plugin from the repository root:

```bash
agy plugin install .
```

### Optional Statusline and Python Override

Install the statusline into `~/.gemini/antigravity-cli/settings.json` (writes a one-time backup of your previous `statusLine` setting):

```bash
python scripts/install_statusline.py --install
```

On Unix (macOS/Linux), substitute `python3` for `python`.

If the polyglot launcher (`scripts/pyrun.cmd`) cannot locate Python 3.10+ automatically, set a validated interpreter override:

```bash
python scripts/install_statusline.py --set-python <python-cmd-or-path>
```

Check current installation status:

```bash
python scripts/install_statusline.py --status
```

## Skill Commands

- `/commit` — Inspect staged/unstaged changes, confirm staging groups, resolve scope dynamically, and format a Gitmoji Conventional Commit after explicit confirmation.
- `/narrator` — Enable, disable, check status (`on|off|status`), or troubleshoot `narrator.log` / `narrator_state.json` / `narrator_runtime.json`.
- `/timeline` — Run `list`, `show`, `diff`, `restore <id> --dry-run` (before `--apply`), and `prune` over isolated snapshots.

## Reversibility and Uninstall

Disable the plugin in Antigravity CLI:

```bash
agy plugin disable better-agy
```

Restore your original `statusLine` configuration from the saved backup:

```bash
python scripts/install_statusline.py --uninstall
```

## Contributing and Verification

See `docs/AGENTS.md` for repository architecture, Python standard-library constraints, commit rules, and QA standards.

Run the test suite and strict plugin validation from the repository root:

```bash
python -m pytest -v
agy plugin validate --strict .
```
