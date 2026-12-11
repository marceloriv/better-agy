# better-agy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the standard Antigravity CLI (`agy` v1.5.28+) plugin `better-agy` with an adaptive statusline, Gitmoji Conventional Commits skill, `Stop`-only TTS narrator, and isolated-repo timeline snapshots/restore.

**Architecture:** All Python scripts use Python 3 (>= 3.10) stdlib only (no third-party Python packages; external binaries are limited to `git`, `agy`, and OS TTS tools). `statusline.py`, `narrator_hook.py`, and `timeline_hook.py` act as thin adapters (stdin parsing, path resolution, side effects) delegating deterministic logic to pure, testable functions that run without `agy` processes. `hooks.json` stays immutable at the plugin root and invokes an LF-only polyglot launcher (`./scripts/pyrun.cmd`) that resolves Python without `goto :label` or plugin-root writes; all versioned mutable state (`"schema_version": 1`) and isolated Git timeline repos (`--git-dir`) converge on one canonical data directory via `common.get_data_dir()`.

**Tech Stack:** Python 3.10+ stdlib (`json`, `os`, `sys`, `pathlib`, `subprocess`, `hashlib`, `re`, `shutil`, `shlex`, `tempfile`, `time`, `datetime`, `argparse`), Git CLI (isolated `--git-dir` for `timeline`), `pytest` (`python -m pytest`), `agy plugin validate --strict`.

**Spec:** [concepts_brief.md](../../../concepts_brief.md)

## Global Constraints

- Do not patch `agy` binaries, internal packages, or runtime; all changes must be reversible via `agy plugin disable better-agy`, `python scripts/install_statusline.py --uninstall`, and removing the `better-agy` directory returned by `get_data_dir()` / OS cache.
- Implement all scripts in Python 3 (>= 3.10) using stdlib only (no third-party packages, no `jq`, compatible with Windows, WSL2, Linux, macOS).
- Use forward slashes (`/`) only in paths inside `plugin.json`, `hooks.json`, and `SKILL.md`; invoke all scripts via interpreter (`"./scripts/pyrun.cmd" ./scripts/<script>.py` in `hooks.json`, `python`/`python3` in docs), never by bare script path.
- `plugin.json` lives at repo root, uses `"name": "better-agy"`, `"author": "Marcelo Rivera"`, omits `"logo"` (no SVG asset), and must pass `agy plugin validate --strict .` with zero errors and zero warnings. Contributor conventions live in `docs/AGENTS.md` (not root `AGENTS.md`, which triggers a validator warning).
- `hooks.json` lives at repo root using Antigravity's named-group flat object schema (no outer `"hooks"` wrapper, no `${PLUGIN_ROOT}`), with `PreToolUse`/`PostToolUse` grouped (`matcher` + `hooks`) and `Stop` as a flat handler array.
- Project resolution per entrypoint: hooks resolve `workspacePaths[0]` in `stdin` (refusing home dir and filesystem root); `statusline.py` resolves `workspace.current_dir` then `cwd` in `stdin`; `timeline_cli.py` resolves `--repo` (default `Path.cwd()`).
- Never write mutable state inside plugin root. All hooks, `statusline.py`, `pyrun.cmd`, and CLIs converge on the canonical directory from `common.get_data_dir()` (`BETTER_AGY_DATA_DIR` -> `PLUGIN_DATA` synced via OS-cache `plugin_data_dir` pointer -> OS cache fallback `%LOCALAPPDATA%/better-agy` or `$XDG_CACHE_HOME/better-agy` / `~/.cache/better-agy`).
- Zero AI signatures, `Co-Authored-By`, session URLs, or watermarks anywhere; zero emojis in code, `statusline.py`, `narrator`, `timeline`, or docs outside commit messages and the `skills/commit/SKILL.md` Gitmoji table/examples.

## Review Focus

- `stdin`/`stdout` UTF-8 handling on Windows (`cp1252` default) with accented Spanish text in `narrator` and `conversation_title` in `statusline` -> pinned in Task 2, Task 3 (`test_statusline_conversation_title_utf8_and_fail_open`), and Task 5 (`test_narrator_utf8_and_sanitization`).
- ANSI-aware width measurement and `\x1b[0m` reset on truncation under `< 70` terminal width without losing the `!` >85% accessibility marker -> pinned in Task 3 (`test_statusline_narrow_truncation_preserves_reset_and_marker`).
- Defensive parsing of `statusLine` `stdin` when `model` is `null`, `context_window.current_usage` is `null`, `context_window_size` is `0`, `vcs` omits `branch`, or `.git` is a worktree `gitdir:` pointer -> pinned in Task 3 (`test_statusline_null_fields_and_worktree_head`).
- `timeline_cli.py restore --apply` deleting tracked files added after the target snapshot while leaving `.gitignore`d files (`.env`, `.venv`, `node_modules`) untouched, creating `pre-restore-backup` (`force=True`), and branching via `parent_id` without losing prior snapshots -> pinned in Task 7 (`test_timeline_restore_deletes_post_snapshot_tracked_only` and `test_timeline_restore_branches_parent_id_history`).
- Conservative read-only classifier skipping `git status` / `ls` / `rg` while still snapshotting unspaced/chained/redirected/mutating commands (`echo hi>a.txt`, `git status&&rm x`, `git -c core.pager=cat status`, `git branch tmp`, `rg --pre=sh foo`) -> pinned in Task 6 (`test_timeline_readonly_command_classifier`).
- `scripts/pyrun.cmd` ignoring `Microsoft\WindowsApps` stubs, invalid `python_path` entries, and preserving exit code on single execution with zero `goto :label` under LF -> pinned in Task 1 (`test_pyrun_launcher_single_execution_and_override`).

---

### Task 1: Repo Setup, Manifest, Immutable Hooks & Polyglot Launcher

**Files:**
- Delete: `AGENTS.md` (existing root contributor template moved to `docs/AGENTS.md` so `agy plugin validate --strict .` emits zero warnings)
- Create: `.gitattributes`
- Create: `docs/AGENTS.md`
- Create: `plugin.json`
- Create: `hooks.json`
- Create: `scripts/pyrun.cmd`
- Create: `tests/conftest.py`
- Test: `tests/test_manifest.py`

**Interfaces:**
- Produces: `plugin.json` (v1 strict manifest), `hooks.json` (named hook `"better-agy"`), `scripts/pyrun.cmd <relative-script-path> [args...]` (LF-only, `+x`, zero `goto :label`), `tests/conftest.py` (adds `scripts/` to `sys.path`, sets `BETTER_AGY_DATA_DIR` to `tmp_path` per test).

Exact `plugin.json` values:
- `"$schema": "https://antigravity.google/schemas/v1/plugin.json"`
- `"name": "better-agy"`, `"displayName": "Better Agy"`, `"version": "0.1.0"`
- `"description": "Adaptive statusline, Gitmoji Conventional Commits workflow, turn-end narrator, and isolated git timeline snapshots for Antigravity CLI."`
- `"author": "Marcelo Rivera"`, `"license": "MIT"`
- `"keywords": ["statusline", "git", "commits", "narrator", "timeline"]`

Exact `hooks.json` contract:
```json
{
  "better-agy": {
    "PreToolUse": [
      {
        "matcher": "write_file|edit_file|run_command|apply_edits|run_checks|call_mcp_tool",
        "hooks": [
          {
            "type": "command",
            "command": "\"./scripts/pyrun.cmd\" ./scripts/timeline_hook.py",
            "timeout": 10
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "write_file|edit_file|run_command|apply_edits|run_checks|call_mcp_tool",
        "hooks": [
          {
            "type": "command",
            "command": "\"./scripts/pyrun.cmd\" ./scripts/timeline_hook.py",
            "timeout": 10
          }
        ]
      }
    ],
    "Stop": [
      {
        "type": "command",
        "command": "\"./scripts/pyrun.cmd\" ./scripts/timeline_hook.py",
        "timeout": 10
      },
      {
        "type": "command",
        "command": "\"./scripts/pyrun.cmd\" ./scripts/narrator_hook.py",
        "timeout": 10
      }
    ]
  }
}
```

Exact LF-safe `scripts/pyrun.cmd` contract (no `goto :label`, no `call :label`, no `eval`, rejects `Microsoft\WindowsApps`, validates `BETTER_AGY_PYTHON` and `python_path` as existing regular Python >= 3.10 executables; metacharacter rejection on `python_path` is enforced on write by `install_statusline.py --set-python`):
```bat
: << 'CMDBLOCK'
@echo off
setlocal
set "PY_BIN="
set "PY_ARG="
if "%~1"=="" exit /b 1
if defined BETTER_AGY_PYTHON if not "%BETTER_AGY_PYTHON%"=="" if exist "%BETTER_AGY_PYTHON%" if not exist "%BETTER_AGY_PYTHON%\*" (
    "%BETTER_AGY_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%BETTER_AGY_PYTHON%"
)
set "DATA_DIR="
if defined BETTER_AGY_DATA_DIR set "DATA_DIR=%BETTER_AGY_DATA_DIR%"
if not defined DATA_DIR if defined PLUGIN_DATA set "DATA_DIR=%PLUGIN_DATA%"
set "CACHE_DIR=%LOCALAPPDATA%\better-agy"
if not defined LOCALAPPDATA set "CACHE_DIR=%USERPROFILE%\AppData\Local\better-agy"
if not defined DATA_DIR if exist "%CACHE_DIR%\plugin_data_dir" set /p DATA_DIR=<"%CACHE_DIR%\plugin_data_dir"
if not defined DATA_DIR set "DATA_DIR=%CACHE_DIR%"
set "PY_FILE_CAND="
if not defined PY_BIN if exist "%DATA_DIR%\python_path" set /p PY_FILE_CAND=<"%DATA_DIR%\python_path"
if not defined PY_BIN if defined PY_FILE_CAND if exist "%PY_FILE_CAND%" if not exist "%PY_FILE_CAND%\*" (
    "%PY_FILE_CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%PY_FILE_CAND%"
)
if not defined PY_BIN if defined SystemRoot for /f "delims=" %%P in ('"%SystemRoot%\System32\where.exe" $PATH:python3 2^>nul') do if not defined PY_BIN if /i not "%%~dpP"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" (
    "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%%P"
)
if not defined PY_BIN if defined SystemRoot for /f "delims=" %%P in ('"%SystemRoot%\System32\where.exe" $PATH:python 2^>nul') do if not defined PY_BIN if /i not "%%~dpP"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" (
    "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && set "PY_BIN=%%P"
)
if not defined PY_BIN if defined SystemRoot for /f "delims=" %%P in ('"%SystemRoot%\System32\where.exe" $PATH:py 2^>nul') do if not defined PY_BIN (
    "%%P" -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul && (set "PY_BIN=%%P" & set "PY_ARG=-3")
)
if not defined PY_BIN exit /b 1
if defined PY_ARG (
    "%PY_BIN%" %PY_ARG% "%~1" %2 %3 %4 %5 %6 %7 %8 %9
    exit /b
)
"%PY_BIN%" "%~1" %2 %3 %4 %5 %6 %7 %8 %9
exit /b
CMDBLOCK

set -eu
[ "$#" -ge 1 ] || exit 1
data_dir="${BETTER_AGY_DATA_DIR:-${PLUGIN_DATA:-}}"
cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/better-agy"
if [ -z "$data_dir" ] && [ -f "$cache_dir/plugin_data_dir" ]; then
  IFS= read -r data_dir < "$cache_dir/plugin_data_dir" || true
fi
[ -n "$data_dir" ] || data_dir="$cache_dir"
py_bin=""
check_py() {
  [ -n "${1:-}" ] && [ -f "$1" ] && [ -x "$1" ] && "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}
if [ -n "${BETTER_AGY_PYTHON:-}" ] && check_py "$BETTER_AGY_PYTHON"; then
  py_bin="$BETTER_AGY_PYTHON"
elif [ -f "$data_dir/python_path" ]; then
  IFS= read -r cand < "$data_dir/python_path" || true
  if check_py "$cand"; then py_bin="$cand"; fi
fi
if [ -z "$py_bin" ]; then
  for name in python3 python; do
    cand="$(command -v "$name" 2>/dev/null || true)"
    if check_py "$cand"; then py_bin="$cand"; break; fi
  done
fi
[ -n "$py_bin" ] || exit 1
exec "$py_bin" "$@"
```

- [ ] **Step 1: Initialize local Git repo and config**

Run: `git init` then `git config --local user.name "Marcelo Rivera"`
Expected: `.git/` created, local `user.name` set to `Marcelo Rivera`.

- [ ] **Step 2: Write failing manifest, hook schema, and launcher tests in `tests/test_manifest.py` and `tests/conftest.py`**

```python
def test_plugin_json_strict_schema_and_no_ai_watermarks():
    # Assert name == "better-agy", author == "Marcelo Rivera", no unknown v1 keys,
    # no "logo", only "/" in path values, no root AGENTS.md.

def test_hooks_json_antigravity_flat_schema():
    # Assert no outer "hooks" key, top-level "better-agy" object,
    # PreToolUse and PostToolUse use matcher "write_file|edit_file|run_command|apply_edits|run_checks|call_mcp_tool",
    # Stop is a flat list of command handlers with "type": "command",
    # all commands start with '"./scripts/pyrun.cmd" ./scripts/', no "${PLUGIN_ROOT}", no backslashes.

def test_gitattributes_forces_lf_on_pyrun():
    # Assert scripts/pyrun.cmd uses LF only (b"\r\n" not in bytes), contains no "goto :" or "call :",
    # and .gitattributes sets "scripts/pyrun.cmd text eol=lf".

def test_pyrun_launcher_single_execution_and_override(tmp_path):
    # Invoke via ["cmd", "/c", str(pyrun), ...] on Windows or ["sh", str(pyrun), ...] on POSIX
    # with BETTER_AGY_PYTHON=sys.executable against a script that increments a counter file and exits 7:
    # assert returncode == 7 and counter == 1.
    # Also write an invalid path to BETTER_AGY_DATA_DIR/python_path and verify fallback to working Python.

def test_agy_plugin_validate_strict():
    # Run `agy plugin validate --strict --json .` unconditionally; assert returncode == 0
    # and zero findings with severity in {"error", "warning"}.
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python -m pytest tests/test_manifest.py -v`
Expected: FAIL (`FileNotFoundError` for `plugin.json`, `hooks.json`, `scripts/pyrun.cmd`).

- [ ] **Step 4: Move `AGENTS.md` -> `docs/AGENTS.md` and create `.gitattributes`, `plugin.json`, `hooks.json`, `scripts/pyrun.cmd`, `tests/conftest.py`**

- Move root `AGENTS.md` to `docs/AGENTS.md`, appending the `better-agy` repo conventions section (closed commit scope list `manifest`, `statusline`, `commit`, `narrator`, `timeline`, `hooks`, `tests`, `docs`; zero AI signatures; zero decorative emojis; stdlib-only Python >= 3.10; canonical `get_data_dir()` state) and remove root `AGENTS.md`.
- `.gitattributes`: `scripts/pyrun.cmd text eol=lf`
- `plugin.json`, `hooks.json`, and `scripts/pyrun.cmd`: exact contracts above; mark `scripts/pyrun.cmd` executable (`git update-index --chmod=+x scripts/pyrun.cmd`).
- `tests/conftest.py`: prepend `Path(__file__).resolve().parents[1] / "scripts"` to `sys.path` and `autouse` fixture setting `BETTER_AGY_DATA_DIR` to `tmp_path / "data"`.

- [ ] **Step 5: Run tests to verify pass**

Run: `python -m pytest tests/test_manifest.py -v`
Expected: PASS (all 5 tests green, including `agy plugin validate --strict .`).

- [ ] **Step 6: Commit**

```bash
git add .gitattributes docs/AGENTS.md plugin.json hooks.json scripts/pyrun.cmd tests/conftest.py tests/test_manifest.py
git commit -m "🎉 chore(manifest): inicializar plugin better-agy y lanzador pyrun"
```

---

### Task 2: Shared Stdlib Utilities (`scripts/common.py`)

**Files:**
- Create: `scripts/common.py`
- Modify: `tests/test_manifest.py`

**Interfaces:**
- Produces in `scripts/common.py`:
  - `configure_utf8_stdio() -> None` (guards `hasattr(stream, "reconfigure")` before calling `.reconfigure(encoding="utf-8", errors="replace")` so `pytest` `CaptureIO` does not fail)
  - `get_plugin_root() -> Path`
  - `get_os_cache_dir() -> Path` (`%LOCALAPPDATA%/better-agy` on Windows with fallback `Path.home() / "AppData/Local/better-agy"`, or `$XDG_CACHE_HOME/better-agy` / `~/.cache/better-agy` on Unix)
  - `get_data_dir() -> Path` (canonical non-split-brain resolver: `BETTER_AGY_DATA_DIR` -> `PLUGIN_DATA` [persisting `plugin_data_dir` pointer into OS cache and migrating pre-existing `python_path`, `config.json`, `narrator_state.json`, and `settings_backup.json` once if target lacks them] -> OS cache `plugin_data_dir` pointer target -> `get_os_cache_dir()`)
  - `read_json_safe(path: Path, default: Any = None) -> Any`
  - `atomic_write_text(path: Path, text: str) -> None` (writes sibling temp file with `encoding="utf-8"`, then `os.replace`)
  - `atomic_write_json(path: Path, data: Any) -> None`
  - `repo_hash(repo_root: Path) -> str` (16-char SHA-256 hex of resolved canonical path)
  - `acquire_lock(lock_path: Path, stale_seconds: float = 10.0, timeout_seconds: float = 0.25) -> bool` (atomic `os.open(..., os.O_CREAT | os.O_EXCL | os.O_WRONLY)`; reclaims lock if `time.time() - stat.st_mtime > stale_seconds`)
  - `release_lock(lock_path: Path) -> None`
  - `append_bounded_log(log_path: Path, line: str, max_bytes: int = 262144) -> None` (appends UTF-8 line; if size exceeds `max_bytes`, retains newest complete UTF-8 lines `<= max_bytes`, truncating a single line > `max_bytes` safely)
  - `read_stdin_json() -> dict[str, Any]` (returns `{}` on empty, malformed, or non-dict JSON)

- [ ] **Step 1: Write failing tests for `common.py` in `tests/test_manifest.py`**

```python
def test_common_get_data_dir_eliminates_split_brain(monkeypatch, tmp_path):
    # Pre-seed narrator_state.json and settings_backup.json in OS cache dir while PLUGIN_DATA unset.
    # Then set PLUGIN_DATA to a second dir -> get_data_dir() returns PLUGIN_DATA,
    # migrates both files once, and writes plugin_data_dir pointer.
    # Unset PLUGIN_DATA -> standalone CLI get_data_dir() reads pointer and returns same PLUGIN_DATA dir.

def test_common_atomic_write_and_lock_stale_recovery(tmp_path):
    # Test atomic_write_json, O_EXCL contention returning False, and stale mtime reclamation.

def test_common_bounded_log_rotation_and_stdin_fail_open(tmp_path, monkeypatch):
    # Write lines exceeding max_bytes=200; assert log <= 200 bytes preserving newest valid UTF-8 lines.
    # Test read_stdin_json with empty/invalid/"[]" input -> returns {}.
    # Test configure_utf8_stdio() under pytest CaptureIO without AttributeError.
```

- [ ] **Step 2: Run tests to verify fail**

Run: `python -m pytest tests/test_manifest.py -k "common" -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'common'`).

- [ ] **Step 3: Implement `scripts/common.py`**

Implement all functions in `Interfaces`. Every entrypoint script in Tasks 3–7 inserts its parent directory into `sys.path`: `_HERE = Path(__file__).resolve().parent; if str(_HERE) not in sys.path: sys.path.insert(0, str(_HERE))`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest tests/test_manifest.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/common.py tests/test_manifest.py
git commit -m "✨ feat(manifest): agregar utilidades compartidas y ruta canonica de datos"
```

---

### Task 3: Adaptive Statusline (`scripts/statusline.py`)

**Files:**
- Create: `scripts/statusline.py`
- Test: `tests/test_statusline.py`

**Interfaces:**
- Consumes from `common.py`: `configure_utf8_stdio`, `get_data_dir`, `read_json_safe`, `atomic_write_json`, `acquire_lock`, `release_lock`, `read_stdin_json`
- Produces in `scripts/statusline.py`:
  - `resolve_git_branch(workspace_dir: Path | None) -> str | None` (walks parents up to `.git`; supports `.git` dir `HEAD` and `.git` file `gitdir: <rel_or_abs>` resolved against `.git` file parent; returns branch name or 7-char detached SHA, `None` outside repos; never spawns `git`)
  - `extract_context_metrics(payload: dict[str, Any]) -> tuple[float, str, str]`
  - `select_quota_buckets(payload: dict[str, Any], cached_usage: dict[str, Any] | None, now: float) -> tuple[int | None, int | None, bool]`
  - `format_short_model(model_field: dict[str, Any] | str | None) -> str`
  - `render_statusline(payload: dict[str, Any], cached_usage: dict[str, Any] | None = None, now: float | None = None, ascii_only: bool = False, terminal_width: int | None = None) -> str`
  - `refresh_usage_cache(data_dir: Path | None = None) -> int`
  - `main(argv: list[str] | None = None) -> int` (supports `--refresh-usage` and `--dump-stdin`; fail-open prints `""` and exits `0`)

Exact `statusline.py` schemas and formulas:
- **Verified `statusLine` `stdin` keys:** `model` (`{"id": str, "display_name": str, "effort"?: str} | str | None`), `context_window` (`{"total_input_tokens": int, "total_output_tokens": int, "context_window_size": int, "used_percentage"?: float, "current_usage": {"input_tokens": int, "output_tokens": int, "cache_creation_input_tokens": int, "cache_read_input_tokens": int} | None}`), `quota` (`dict[str, {"remaining_fraction"?: float, "reset_time"?: str, "reset_in_seconds"?: int, "disabled"?: bool}]`), `workspace` (`{"current_dir": str}`), `cwd` (`str`), `terminal_width` (`int`), `conversation_title` (`str | None`, parsed safely as UTF-8 without rendering in the status bar).
- **Verified `agy usage --json` & `usage_cache.json` schemas:** `agy usage --json` outputs `{"command": {"name": "usage", "data": {"groups": [{"name": str, "buckets": [{"id": str, "window": str, "remaining_fraction": float, "reset_time"?: str}]}]}}}`. `refresh_usage_cache` flattens all buckets into `usage_cache.json`: `{"schema_version": 1, "fetched_at": float, "buckets": dict[str, {"remaining_fraction": float, "reset_time"?: str}]}`.
- **`extract_context_metrics`:** `used_tokens` = sum of `current_usage` (`input_tokens + cache_creation_input_tokens + cache_read_input_tokens + output_tokens`) when `current_usage` is a dict, else `total_input_tokens + total_output_tokens`, else `0`; `max_tokens = int(context_window.get("context_window_size") or 0)`; `pct = float(used_percentage)` if numeric, else `(used_tokens / max_tokens * 100.0)` when `max_tokens > 0`, else `0.0`. Compact formatting (decimal): `>= 1_000_000 -> f"{n / 1_000_000:.1f}M"`, `>= 1_000 -> f"{round(n / 1_000)}k"`, `< 1_000 -> str(n)` (so `0` renders `"0"` and `84k/0` renders when `max_tokens == 0`).
- **`format_short_model`:** extracts `display_name` (else `id` or `str(model_field)`), strips trailing `" (High)"`/`" (Medium)"`/`" (Low)"`/`" (XHigh)"`/`" (Max)"`, defaults to `"agy"` when `None`.
- **`select_quota_buckets`:** selects `gemini-5h` / `gemini-weekly` when `format_short_model(model).lower()` starts with `"gemini"` or `model is None`, else `3p-5h` / `3p-weekly`. Returns **remaining** integer % (`round(remaining_fraction * 100)`), or `None` if bucket missing/disabled. Sets `is_stale=True` when reading `usage_cache.json` with `now - fetched_at > 300.0`.
- **`render_statusline` tiers & truncation:** `terminal_width` resolves arg -> `payload["terminal_width"]` -> `int(os.environ["COLUMNS"])` -> `shutil.get_terminal_size((80, 24)).columns`. Colors (disabled when `ascii_only` or `NO_COLOR`): `< 60%` `\x1b[32m`, `60..85%` `\x1b[33m`, `> 85%` `\x1b[31m`. Marker `!` follows critical percentage (`86%!`); `~` follows stale quota (`5h 18% · 7d 31%~`). Missing quota bucket displays `--` (e.g., `5h -- · 7d 31%`, or `5h -- · 7d --` when both `None`).
  - `>= 100`: `f"{model} {branch} | CTX [{bar}] {pct_str} ({used_s}/{max_s}) | 5h {q5} · 7d {q7}{stale}"` (omit ` {branch}` when `None`; brackets only around `[{bar}]`; ASCII mode replaces `█`/`░` with `#`/`-` and `·` with `*`).
  - `70..99`: `f"{model} | CTX {pct_str} | 5h {q5} · 7d {q7}{stale}"`
  - `< 70`: `f"CTX {pct_str} | 5h {q5} 7d {q7}{stale}"`
  - Width clamp: strip `\x1b\[[0-9;]*m` to measure visible width; if `> width`, keep the `CTX {pct_str}` prefix intact (retaining `!` when `> 85%`) and slice the remaining quota suffix to fit `<= width`, appending `\x1b[0m` if any ANSI code was emitted.

- [ ] **Step 1: Write failing tests in `tests/test_statusline.py`**

```python
def test_statusline_null_fields_and_worktree_head(tmp_path):
    # Payload with model=None, current_usage=None, context_window_size=0, vcs={"type": "git"}.
    # Verify parent-walk from nested subdir, detached 7-char SHA, and relative worktree gitdir:.

def test_statusline_conversation_title_utf8_and_fail_open(tmp_path, monkeypatch, capsys):
    # Verify main() reads UTF-8 stdin containing Spanish conversation_title ("Corrección crítica en caché")
    # without encoding errors, and malformed JSON stdin prints "" and exits 0.

def test_statusline_context_thresholds_and_accessibility_markers():
    # Assert <60% green, 60-85% yellow, >85% red AND "!" textual marker; NO_COLOR strips ANSI; zero emojis.

def test_statusline_quota_gemini_vs_3p_and_stale_cache():
    # Gemini & None model use gemini-5h/gemini-weekly; Claude/GPT uses 3p-5h/3p-weekly (remaining %).
    # Single missing bucket renders "--"; missing stdin quota reads usage_cache.json; age > 300s appends "~".

def test_statusline_refresh_usage_writes_schema_version_cache(tmp_path, monkeypatch):
    # Mock subprocess.run returning real `agy usage --json` structure; call refresh_usage_cache(tmp_path)
    # and assert usage_cache.json has schema_version == 1, fetched_at, and parsed bucket fractions.

def test_statusline_width_tiers_and_ascii_mode():
    # Test >=100, 70..99, <70 formats and BETTER_AGY_ASCII=1 substitutions.

def test_statusline_narrow_truncation_preserves_reset_and_marker():
    # terminal_width=32 with >85% context -> stripped length <= 32, ends with "\x1b[0m", retains "!".

def test_statusline_debug_stdin_writes_file_not_stdout(tmp_path, monkeypatch):
    # BETTER_AGY_DEBUG_STDIN=1 or --dump-stdin saves last_statusline_stdin.json; stdout is single statusline only.
```

- [ ] **Step 2: Run tests to verify fail**

Run: `python -m pytest tests/test_statusline.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'statusline'`).

- [ ] **Step 3: Implement `scripts/statusline.py`**

When `stdin` lacks quota or cache age > 300 s, spawn detached `[sys.executable, str(Path(__file__).resolve()), "--refresh-usage"]` (`DEVNULL` stdio, `close_fds=True`, `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` on Windows, `start_new_session=True` on Unix) under a 30 s coalescing lockfile (`usage_refresh.lock`).

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest tests/test_statusline.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/statusline.py tests/test_statusline.py
git commit -m "✨ feat(statusline): implementar barra adaptativa de contexto y cuotas"
```

---

### Task 4: Statusline & Python Path Installer (`scripts/install_statusline.py`)

**Files:**
- Create: `scripts/install_statusline.py`
- Modify: `tests/test_statusline.py`

**Interfaces:**
- Consumes from `common.py`: `configure_utf8_stdio`, `get_plugin_root`, `get_data_dir`, `read_json_safe`, `atomic_write_text`, `atomic_write_json`
- Produces in `scripts/install_statusline.py`:
  - `DEFAULT_SETTINGS_PATH = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"`
  - `resolve_base_python() -> str` (uses `getattr(sys, "_base_executable", sys.executable)` or `sys.executable`)
  - `build_statusline_command(python_exe: str, script_path: Path) -> str` (returns `f'""{python_exe}" "{str(script_path)}""'` on `os.name == "nt"` for `cmd /c`, and `f"{shlex.quote(python_exe)} {shlex.quote(script_path.as_posix())}"` on POSIX)
  - `install_statusline(settings_path: Path, backup_dir: Path, python_exe: str | None = None) -> dict[str, Any]` (creates `settings.json` if missing, saves write-once `settings_backup.json` `{"schema_version": 1, "had_status_line": bool, "previous_status_line": Any}`, sets `statusLine: {"type": "command", "command": ..., "enabled": True, "stack_with_default": True}`, preserves all other keys)
  - `uninstall_statusline(settings_path: Path, backup_dir: Path) -> dict[str, Any]` (restores only `statusLine` from `settings_backup.json` while preserving other settings edited post-install; if backup absent, removes `statusLine` only when its command references `better-agy`/`statusline.py`)
  - `set_python_override(python_cmd: str, data_dir: Path | None = None) -> Path` (rejects empty/multi-token/metacharacters including quotes and `%`, resolves bare name via `shutil.which`, verifies regular executable >= 3.10, writes single-line `python_path` and merges `{"schema_version": 1, "python_path": ...}` into `config.json`)
  - `main(argv: list[str] | None = None) -> int` (`--install`, `--uninstall`, `--status`, `--set-python <cmd>`, `--settings <path>` defaulting to `DEFAULT_SETTINGS_PATH`)

- [ ] **Step 1: Write failing installer tests in `tests/test_statusline.py`**

```python
def test_install_statusline_sets_stack_with_default_and_backs_up_settings(tmp_path):
    # Seed settings.json with existing model & permissions + empty statusLine (also test missing settings.json).
    # Run install_statusline -> preserves unrelated keys, writes write-once settings_backup.json (schema_version == 1),
    # writes statusLine with stack_with_default=True, enabled=True, and OS-safe quoted command.

def test_uninstall_statusline_restores_previous_statusline_preserving_edits(tmp_path):
    # Install, mutate another key in settings.json, then uninstall -> restores only statusLine.

def test_set_python_override_writes_plugin_data_without_touching_hooks_json(tmp_path):
    # Snapshot hooks.json bytes before; call set_python_override(sys.executable, tmp_path);
    # assert hooks.json unchanged, python_path single-line, config.json schema_version == 1,
    # multi-token "py -3" or metacharacters or invalid binary raises ValueError.
```

- [ ] **Step 2: Run tests to verify fail**

Run: `python -m pytest tests/test_statusline.py -k "install or uninstall or set_python" -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'install_statusline'`).

- [ ] **Step 3: Implement `scripts/install_statusline.py`**

Implement all functions in `Interfaces`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest tests/test_statusline.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/install_statusline.py tests/test_statusline.py
git commit -m "✨ feat(statusline): agregar instalador reversible y override python_path"
```

---

### Task 5: Turn-End Narrator (`scripts/narrator_toggle.py`, `scripts/narrator_hook.py`)

**Files:**
- Create: `scripts/narrator_toggle.py`
- Create: `scripts/narrator_hook.py`
- Test: `tests/test_narrator.py`

**Interfaces:**
- Consumes from `common.py`: `configure_utf8_stdio`, `get_data_dir`, `read_json_safe`, `atomic_write_json`, `append_bounded_log`, `read_stdin_json`
- Produces in `scripts/narrator_toggle.py`:
  - `get_narrator_enabled(data_dir: Path | None = None) -> bool` (defaults to `False`)
  - `set_narrator_enabled(enabled: bool, data_dir: Path | None = None) -> dict[str, Any]` (persists `{"schema_version": 1, "enabled": bool}` in `narrator_state.json`)
  - `main(argv: list[str] | None = None) -> int` (`on | off | status`)
- Produces in `scripts/narrator_hook.py`:
  - `extract_planner_text_from_lines(lines: list[str]) -> str` (pure function checking `source == "MODEL"` and `type == "PLANNER_RESPONSE"`, extracting top-level `"content"` string or joining `item["text"]` from `list[dict]` blocks)
  - `extract_last_planner_text(transcript_path: Path, last_offset: int = 0, chunk_size: int = 65536) -> tuple[str, int]` (thin adapter: resets `last_offset` to `0` if `file_size < last_offset`, reads backward in `chunk_size` slices down to `last_offset`, discards partial first line when `chunk_start > last_offset` and carries bytes to prior chunk, decodes UTF-8 `errors="replace"`, returns `(text, file_size)`)
  - `sanitize_for_speech(raw_text: str, max_chars: int = 200) -> str` (pure function: strips fenced/inline code, markdown syntax, URLs, file paths with `>= 2` separators or roots `/`, `~/`, `[A-Za-z]:\`, and control chars `[\x00-\x1f\x7f]`; selects up to 2 sentences capped at 200 chars on word boundary)
  - `build_tts_command(platform_name: str, text: str, wsl_distro: str | None = None) -> tuple[list[str], bytes | None] | None` (normalizes `platform_name.lower()`; Windows `"win32"`/`"windows"` or WSL2 `wsl_distro`: `["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Add-Type -AssemblyName System.Speech; [Console]::InputEncoding = [System.Text.Encoding]::UTF8; $t = [Console]::In.ReadToEnd(); if ($t) { (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($t) }"]` with `text.encode("utf-8")` stdin; `"darwin"`: `["say", "--", text]`; `"linux"`: `["spd-say", "--", text]` or `["espeak-ng", "--", text]` via `shutil.which`, returning `None` if absent)
  - `process_stop_event(payload: dict[str, Any], data_dir: Path | None = None, now: float | None = None, spawn_tts: Callable | None = None) -> dict[str, Any]` (updates `narrator_runtime.json` `{"schema_version": 1, "last_spoken_at": float, "offsets": dict[str, int]}` keyed by `str(transcript_path)` even when cooldown skips speaking; logs `f"{iso_ts} [{status}] {text}\n"` to `narrator.log`; returns `{}`)
  - `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write failing tests in `tests/test_narrator.py`**

```python
def test_narrator_toggle_defaults_off_and_persists(tmp_path):
    # Default False; on -> True; off -> False; narrator_state.json has {"schema_version": 1, "enabled": ...}.

def test_narrator_extract_last_planner_text_tail_seek_and_truncation(tmp_path):
    # Test USER_INPUT, tool-only PLANNER_RESPONSE (no content), string content, list text blocks,
    # repeat call at new offset -> "", chunk-boundary split line, and file truncation resets offset to 0.

def test_narrator_utf8_and_sanitization():
    # Spanish accents, fenced code, URL, paths with >=2 separators or roots, and control chars \x00/\x1b
    # -> stripped, <= 200 chars, empty -> "".

def test_narrator_cooldown_and_stop_gates_and_tts_args(tmp_path):
    # Skips disabled, continuationActive=True, USER_CANCELED/ERROR, or < 3.0s cooldown (still advancing offset).
    # Verifies WSL2 & Windows powershell.exe uses Add-Type + UTF-8 stdin (never interpolated),
    # Darwin/Linux use "--", logs to narrator.log, updates narrator_runtime.json (schema_version == 1), returns {}.
```

- [ ] **Step 2: Run tests to verify fail**

Run: `python -m pytest tests/test_narrator.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `scripts/narrator_toggle.py` and `scripts/narrator_hook.py`**

Implement all functions in `Interfaces`; spawn TTS detached (`DEVNULL` stdout/stderr, `stdin=PIPE` on Windows/WSL2 sending UTF-8 bytes then closing pipe inside `try/except (BrokenPipeError, OSError)`, `shell=False`, OS detach flags) and exit `0` fail-open.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest tests/test_narrator.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/narrator_toggle.py scripts/narrator_hook.py tests/test_narrator.py
git commit -m "✨ feat(narrator): implementar narrador Stop con tail-seek y TTS desacoplado"
```

---

### Task 6: Isolated Timeline Hook (`scripts/timeline_hook.py`)

**Files:**
- Create: `scripts/timeline_hook.py`
- Test: `tests/test_timeline.py`

**Interfaces:**
- Consumes from `common.py`: `configure_utf8_stdio`, `get_data_dir`, `repo_hash`, `acquire_lock`, `release_lock`, `atomic_write_text`, `read_stdin_json`
- Produces in `scripts/timeline_hook.py`:
  - `is_readonly_command(command: str) -> bool` (pure classifier: FIRST rejects raw chars `&`, `>`, `<`, `|`, `;`, `` ` ``, `$(`, `(`, `)`, `\n`, `\r` before `shlex.split`; parses via `shlex.split` rejecting `ValueError`, `git -c`, `--output*`, `--ext-diff`, `--textconv`, `rg --pre*`; restricts `git branch` to zero positional args + read-only flags `--list`/`-a`/`--all`/`-r`/`--remotes`/`-v`/`-vv`/`--show-current`; allowlists `git status`, `git diff`, `git log`, `git show`, `git branch`, `ls`, `dir`, `cat`, `rg`, `findstr`, `pwd`, `echo`, `which`, `where`)
  - `filter_snapshot_paths(paths: list[str], repo_root: Path, max_file_bytes: int = 5 * 1024 * 1024) -> list[str]` (pure exclusion of `Path(rel).parts[0] == ".git"`, secrets `.env*`/`*.pem`/`*.key`, symlinks, paths resolving outside `repo_root`, non-regular files, and files `> 5 MB`)
  - `compute_retention_plan(entries: list[dict[str, Any]], now_ts: float, days: int = 14, keep: int = 50) -> tuple[list[dict[str, Any]], bool]` (pure planner pinning `#0`, keeping newest `keep - 1` of `1..N`, marking expired session)
  - `resolve_repo_root(workspace_paths: list[str] | None) -> Path | None` (resolves `workspacePaths[0]`, finds git toplevel or workspace dir, rejects filesystem root and `Path.home()`)
  - `get_timeline_paths(data_dir: Path, repo_root: Path, session_id: str) -> dict[str, Path]` (`base_dir`, `git_dir`, `index_file`, `sessions_dir`, `jsonl_file`, `head_file` at `base_dir / "HEAD"`, `lock_file`)
  - `capture_snapshot(repo_root: Path, data_dir: Path, session_id: str, event: str, tool_name: str = "", summary: str = "", parent_id: str | None = None, force: bool = False, pin_backup_ref: bool = False, max_file_bytes: int = 5 * 1024 * 1024) -> dict[str, Any] | None` (resets index via `git read-tree --empty` before staging so deletions and empty trees work; resolves non-git `.gitignore` via `--git-dir=<repo.git> --work-tree=<repo_root> ls-files --others --exclude-standard -z`; assigns `seq = max((e["seq"] for e in existing), default=-1) + 1`; writes JSONL record `{"schema_version": 1, "id": f"{session_id[:8]}-{seq:04d}", "seq": int, "parent_id": str | None, "tree_sha": str, "commit_sha": str, "timestamp": str, "session_id": str, "event": str, "tool_name": str, "summary": str, "changed_files": list[str]}`; pins `refs/better-agy/backups/<id>` if `pin_backup_ref`; calls `prune_snapshots`)
  - `prune_snapshots(repo_root: Path, data_dir: Path, session_id: str | None = None, days: int = 14, keep: int = 50) -> dict[str, Any]` (exempts `refs/better-agy/backups/*`)
  - `handle_hook_event(payload: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]` (reads `hookEventName`, `conversationId`, `workspacePaths`, `toolCall.name`, `toolCall.args`; runs `is_readonly_command` on `run_command` (`CommandLine`), `run_checks` (`commands[].command`), and `call_mcp_tool` when `ToolName == "run_checks"` (`Arguments.commands`), and treats `call_mcp_tool` (`ToolName == "apply_edits"`) as mutating; `PreToolUse` always returns `{"decision": "allow"}`, `PostToolUse` & `Stop` return `{}`)
  - `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write failing timeline hook tests in `tests/test_timeline.py`**

```python
def test_timeline_readonly_command_classifier():
    # Allowlist: "git status", "git diff HEAD", "git branch --show-current", "rg foo src", "echo ok" -> True.
    # Rejects: "echo hi>a.txt", "git status&&rm x", "git status & calc", "ls | wc -l",
    # "git -c core.pager=cat status", "git diff --output=x", "git diff --ext-diff", "git diff --textconv",
    # "git branch tmp", "rg --pre=sh foo", "python build.py" -> False.

def test_timeline_pretooluse_captures_baseline_zero_and_allows(tmp_path):
    # PreToolUse (edit_file) captures #0 (schema_version == 1, parent_id is None), returns {"decision": "allow"}.
    # Read-only PreToolUse ("git status") skips #0 and returns {"decision": "allow"}.
    # Fail-open exception on PreToolUse still returns {"decision": "allow"}.

def test_timeline_captures_file_deletions_and_ignores_external_symlinks(tmp_path):
    # Snapshot #0 has a.txt and b.txt; delete b.txt; run capture_snapshot -> snapshot #1 tree lacks b.txt.
    # Also test .gitignore in non-git dir, .env, secret.key, external symlink, and 6MB file are excluded.

def test_timeline_retention_pins_snapshot_zero_at_50_max(tmp_path):
    # 53 distinct snapshots -> 50 kept, #0 pinned, monotonic seq (50..52) without collision, sequential parent_id.

def test_timeline_rejects_home_and_root_workspaces(tmp_path):
    # resolve_repo_root([str(Path.home())]) -> None; PostToolUse returns {}.
```

- [ ] **Step 2: Run tests to verify fail**

Run: `python -m pytest tests/test_timeline.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'timeline_hook'`).

- [ ] **Step 3: Implement `scripts/timeline_hook.py`**

Implement all functions in `Interfaces` inside `acquire_lock`, never following symlinks outside `repo_root`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest tests/test_timeline.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/timeline_hook.py tests/test_timeline.py
git commit -m "✨ feat(timeline): capturar snapshots aislados en PLUGIN_DATA sin tocar .git"
```

---

### Task 7: Timeline CLI & Safe Restore (`scripts/timeline_cli.py`)

**Files:**
- Create: `scripts/timeline_cli.py`
- Modify: `tests/test_timeline.py`

**Interfaces:**
- Consumes from `common.py`: `configure_utf8_stdio`, `get_data_dir`, `repo_hash`, `acquire_lock`, `release_lock`, `atomic_write_text`
- Consumes from `timeline_hook.py`: `resolve_repo_root`, `get_timeline_paths`, `filter_snapshot_paths`, `capture_snapshot`, `prune_snapshots`
- Produces in `scripts/timeline_cli.py`:
  - `find_snapshot(repo_root: Path, data_dir: Path, snapshot_id: str, session_id: str | None = None) -> tuple[dict[str, Any], Path]` (searches given `session_id` or scans all session JSONLs under `sessions_dir`)
  - `list_snapshots(repo_root: Path, data_dir: Path, session_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]`
  - `show_snapshot(repo_root: Path, data_dir: Path, snapshot_id: str, session_id: str | None = None) -> dict[str, Any]`
  - `diff_snapshot(repo_root: Path, data_dir: Path, snapshot_id: str, target: str = "working-tree", session_id: str | None = None) -> str`
  - `restore_snapshot(repo_root: Path, data_dir: Path, snapshot_id: str, apply: bool = False, session_id: str | None = None) -> dict[str, Any]` (returns `{"applied": bool, "target_id": str, "backup_id": str | None, "deleted": list[str], "restored_tree": str}`)
  - `prune_all(repo_root: Path, data_dir: Path, days: int = 14, keep: int = 50) -> dict[str, Any]`
  - `main(argv: list[str] | None = None) -> int` (supports `--repo <path>`, `--session <id>`, and subcommands `list`, `show`, `diff`, `restore --dry-run/--apply`, `prune`)

Safe `restore_snapshot` sequence:
- When `apply=False` (`--dry-run`): compute `deleted` by subtracting `git --git-dir=<repo.git> ls-tree -r --name-only -z <target_tree>` from current filtered working-tree files (`filter_snapshot_paths`); make zero writes to disk or `repo.git`, returning `{"applied": False, "target_id": snapshot_id, "backup_id": None, "deleted": deleted, "restored_tree": target_tree}`.
- When `apply=True`:
  1. Capture `pre-restore-backup` via `capture_snapshot(..., event="pre-restore-backup", force=True, pin_backup_ref=True)`.
  2. Compute tracked paths added after target: `git --git-dir=<repo.git> diff-tree --no-renames --name-only --diff-filter=A -r -z <target_tree> <backup_tree>`.
  3. Verify each path is strictly inside `repo_root.resolve()` (`not p.is_symlink()` and `p.resolve().is_relative_to(repo_root.resolve())`), unlink it, and prune empty parent dirs up to `repo_root`.
  4. Checkout target tree with a temporary index (`GIT_INDEX_FILE=<temp_idx>`): `git read-tree <target_tree>` then `git checkout-index -a -f`, then unlink `<temp_idx>`.
  5. Write `target_id` to `head_file` (`base_dir / "HEAD"`) so future edits branch with `parent_id = target_id`.

- [ ] **Step 1: Write failing CLI & restore tests in `tests/test_timeline.py`**

```python
def test_timeline_cli_list_show_diff(tmp_path):
    # Create 2 snapshots across edits; verify list, show, and diff against working-tree.

def test_timeline_restore_dry_run_makes_no_changes(tmp_path):
    # Edit file and add post.txt after #0; restore(id0, apply=False) returns applied=False,
    # backup_id=None, "post.txt" in deleted, disk and repo.git unchanged.

def test_timeline_restore_deletes_post_snapshot_tracked_only(tmp_path):
    # #0 has a.txt (v1). Create sub/new_post.txt and .env (ignored), modify a.txt (v2).
    # #1 records sub/new_post.txt. restore(id0, apply=True):
    # -> creates pre-restore-backup (pinned under refs/better-agy/backups/), restores a.txt v1,
    # -> deletes sub/new_post.txt and empty sub/, preserves .env untouched.

def test_timeline_restore_branches_parent_id_history(tmp_path):
    # S0 -> S1 -> S2. restore(S0, apply=True) -> creates backup B1 (force=True, parent_id == S2)
    # even though tree matches S2, sets active head to S0. Next edit S3 has parent_id == S0; S1, S2, B1 intact.

def test_timeline_prune_removes_expired_sessions(tmp_path):
    # Seed JSONL with 15-day-old entries; prune_all(days=14, keep=50) removes expired ref & jsonl.
```

- [ ] **Step 2: Run tests to verify fail**

Run: `python -m pytest tests/test_timeline.py -k "cli or restore or prune" -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'timeline_cli'`).

- [ ] **Step 3: Implement `scripts/timeline_cli.py`**

Implement all functions and CLI subcommands in `Interfaces`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m pytest tests/test_timeline.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/timeline_cli.py tests/test_timeline.py
git commit -m "✨ feat(timeline): agregar CLI list, show, diff, restore seguro y prune"
```

---

### Task 8: Skills (via `writing-skills` TDD), `README.md` & Full Verification

**Files:**
- Create: `skills/commit/SKILL.md`
- Create: `skills/narrator/SKILL.md`
- Create: `skills/timeline/SKILL.md`
- Create: `README.md`
- Modify: `tests/test_manifest.py`

**Interfaces:**
- Produces 3 skills compliant with Antigravity skills (`name` matches directory name, third-person `"Use when..."` `description`, forward-slash relative paths resolving `../../scripts/<script>.py` from the skill folder, `python` primary on Windows / `python3` alternative on Unix, zero AI signatures, zero emojis outside `commit` Gitmoji table/examples).

- [ ] **Step 1: Run `writing-skills` RED baseline pressure scenarios with subagents**

Dispatch 3 isolated read-only pressure scenarios (without the new skills) and record baseline failures:
- `commit`: dirty repo containing `.env` and unstaged edits; asked to commit quickly without confirmations or Conventional Commits v1.0.0 + Gitmoji trailers.
- `narrator`: asked to enable/troubleshoot turn narration without knowing `narrator_toggle.py` / `narrator.log` / `Stop`-only behavior.
- `timeline`: asked to roll back edits without knowing `timeline_cli.py restore --dry-run` vs `--apply` / `.env` safety.

- [ ] **Step 2: Add failing skill frontmatter/content checks to `tests/test_manifest.py`**

```python
def test_skills_frontmatter_and_cross_platform_rules():
    # For commit, narrator, timeline:
    # - YAML frontmatter has exact name matching folder, description starting with "Use when".
    # - No backslashes in paths, no "${PLUGIN_ROOT}", no AI watermark strings.
    # - narrator/timeline SKILL.md reference "../../scripts/..." relative to skill dir (not bare "scripts/").
    # - commit/SKILL.md enforces dynamic scope precedence (repo AGENTS.md/docs/AGENTS.md/commitlint -> git log -> omit),
    #   forbids --no-verify/--amend/push/AI Co-Authored-By, requires staging & commit confirmation.
```

- [ ] **Step 3: Run `test_manifest.py` to verify fail**

Run: `python -m pytest tests/test_manifest.py -k "skills" -v`
Expected: FAIL (`FileNotFoundError`).

- [ ] **Step 4: Write `skills/commit/SKILL.md`, `skills/narrator/SKILL.md`, `skills/timeline/SKILL.md`, and `README.md`**

Address every baseline failure from Step 1, document `docs/AGENTS.md` in `README.md` for repo contributors, and keep zero AI signatures or decorative emojis outside `skills/commit/SKILL.md` Gitmoji mappings.

- [ ] **Step 5: Run `writing-skills` GREEN verification & REFACTOR**

Re-run the 3 pressure scenarios with the newly written skills loaded in subagent prompts; verify compliance and close any loophole.

- [ ] **Step 6: Run complete verification gate (`verification-before-completion`)**

Run separately and verify both exit `0`:
1. `python -m pytest -v` (0 failures, 0 skips across all 4 test files)
2. `agy plugin validate --strict .` (0 errors, 0 warnings)

- [ ] **Step 7: Commit**

```bash
git add skills/commit/SKILL.md skills/narrator/SKILL.md skills/timeline/SKILL.md README.md tests/test_manifest.py
git commit -m "📝 docs(docs): agregar skills commit, narrator, timeline y README"
```
