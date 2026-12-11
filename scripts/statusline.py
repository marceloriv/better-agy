from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from common import (  # noqa: E402
    acquire_lock,
    atomic_write_json,
    configure_utf8_stdio,
    get_data_dir,
    read_json_safe,
    read_stdin_json,
    release_lock,
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_MODEL_SUFFIX_RE = re.compile(r"\s+\((?:High|Medium|Low|XHigh|Max)\)$", re.IGNORECASE)

_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"
_RED = "\x1b[31m"
_RESET = "\x1b[0m"

_USAGE_CACHE_TTL = 300.0
_USAGE_LOCK_TTL = 30.0
_BAR_WIDTH = 10


def _to_int(value: Any) -> int:
    if _is_number(value):
        return int(value)
    return 0


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _format_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{round(count / 1_000)}k"
    return str(count)


def _visible_len(text: str) -> int:
    return len(_ANSI_RE.sub("", text))


def _resolve_head_path(dot_git: Path) -> Path | None:
    if dot_git.is_dir():
        return dot_git / "HEAD"
    if dot_git.is_file():
        try:
            content = dot_git.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("gitdir:"):
                raw_dir = stripped[7:].strip()
                if not raw_dir:
                    return None
                target = Path(raw_dir)
                if not target.is_absolute():
                    target = (dot_git.parent / target).resolve()
                return target / "HEAD"
    return None


def resolve_git_branch(workspace_dir: Path | None) -> str | None:
    """Resolve current branch or 7-char detached SHA without spawning git."""
    if workspace_dir is None:
        return None
    start = Path(workspace_dir)
    if start.is_file():
        start = start.parent

    head_path: Path | None = None
    for candidate in (start, *start.parents):
        dot_git = candidate / ".git"
        if dot_git.exists():
            head_path = _resolve_head_path(dot_git)
            break

    if head_path is None or not head_path.is_file():
        return None

    try:
        head = head_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None

    if not head:
        return None
    if head.startswith("ref:"):
        ref = head[4:].strip()
        if ref.startswith("refs/heads/"):
            return ref[len("refs/heads/") :]
        return ref.rsplit("/", 1)[-1] if ref else None
    return head[:7]


def format_short_model(model_field: dict[str, Any] | str | None) -> str:
    """Return a concise model label without reasoning effort suffixes."""
    if model_field is None:
        return "agy"
    if isinstance(model_field, dict):
        raw = model_field.get("display_name") or model_field.get("id") or ""
        name = str(raw).strip()
    else:
        name = str(model_field).strip()
    name = _MODEL_SUFFIX_RE.sub("", name).strip()
    return name or "agy"


def extract_context_metrics(payload: dict[str, Any]) -> tuple[float, str, str]:
    """Extract context usage percentage and compact token strings."""
    cw = payload.get("context_window")
    if not isinstance(cw, dict):
        cw = {}

    cur = cw.get("current_usage")
    if isinstance(cur, dict):
        used_tokens = (
            _to_int(cur.get("input_tokens"))
            + _to_int(cur.get("cache_creation_input_tokens"))
            + _to_int(cur.get("cache_read_input_tokens"))
            + _to_int(cur.get("output_tokens"))
        )
    else:
        used_tokens = _to_int(cw.get("total_input_tokens")) + _to_int(
            cw.get("total_output_tokens")
        )

    max_tokens = _to_int(cw.get("context_window_size"))
    raw_pct = cw.get("used_percentage")
    if _is_number(raw_pct):
        pct = float(raw_pct)
    elif max_tokens > 0:
        pct = (used_tokens / max_tokens) * 100.0
    else:
        pct = 0.0

    return (pct, _format_tokens(used_tokens), _format_tokens(max_tokens))


def _bucket_remaining_pct(buckets: dict[str, Any], key: str) -> int | None:
    entry = buckets.get(key)
    if not isinstance(entry, dict) or entry.get("disabled") is True:
        return None
    frac = entry.get("remaining_fraction")
    if _is_number(frac):
        return round(float(frac) * 100)
    return None


def select_quota_buckets(
    payload: dict[str, Any],
    cached_usage: dict[str, Any] | None,
    now: float,
) -> tuple[int | None, int | None, bool]:
    """Select 5h/weekly remaining percentages and staleness for active model."""
    model = payload.get("model")
    use_gemini = model is None or format_short_model(model).lower().startswith("gemini")
    key_5h, key_7d = (
        ("gemini-5h", "gemini-weekly") if use_gemini else ("3p-5h", "3p-weekly")
    )

    stdin_quota = payload.get("quota")
    if isinstance(stdin_quota, dict) and len(stdin_quota) > 0:
        buckets = stdin_quota
        is_stale = False
    elif isinstance(cached_usage, dict) and isinstance(cached_usage.get("buckets"), dict):
        buckets = cached_usage["buckets"]
        fetched_at = cached_usage.get("fetched_at")
        is_stale = (not _is_number(fetched_at)) or (
            now - float(fetched_at) > _USAGE_CACHE_TTL
        )
    else:
        return (None, None, False)

    return (
        _bucket_remaining_pct(buckets, key_5h),
        _bucket_remaining_pct(buckets, key_7d),
        is_stale,
    )


def _resolve_terminal_width(
    payload: dict[str, Any], terminal_width: int | None
) -> int:
    if (
        isinstance(terminal_width, int)
        and not isinstance(terminal_width, bool)
        and terminal_width > 0
    ):
        return terminal_width
    payload_width = payload.get("terminal_width")
    if isinstance(payload_width, int) and not isinstance(payload_width, bool) and payload_width > 0:
        return payload_width
    env_cols = os.environ.get("COLUMNS", "").strip()
    if env_cols:
        try:
            parsed = int(env_cols)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return shutil.get_terminal_size((80, 24)).columns


def _resolve_workspace_dir(payload: dict[str, Any]) -> Path | None:
    ws = payload.get("workspace")
    ws_raw = ws.get("current_dir") if isinstance(ws, dict) else None
    if isinstance(ws_raw, str) and ws_raw.strip():
        return Path(ws_raw.strip())
    cwd_raw = payload.get("cwd")
    if isinstance(cwd_raw, str) and cwd_raw.strip():
        return Path(cwd_raw.strip())
    return None


def _format_bar(pct: float, ascii_only: bool) -> str:
    clamped = max(0.0, min(100.0, pct))
    filled = round((clamped / 100.0) * _BAR_WIDTH)
    fill_ch = "#" if ascii_only else "█"
    empty_ch = "-" if ascii_only else "░"
    return f"{fill_ch * filled}{empty_ch * (_BAR_WIDTH - filled)}"


def _format_pct_token(pct: float, use_color: bool) -> str:
    marker = "!" if pct > 85.0 else ""
    pct_plain = f"{round(pct)}%{marker}"
    if not use_color:
        return pct_plain
    color = _RED if pct > 85.0 else (_YELLOW if pct >= 60.0 else _GREEN)
    return f"{color}{pct_plain}{_RESET}"


def render_statusline(
    payload: dict[str, Any],
    cached_usage: dict[str, Any] | None = None,
    now: float | None = None,
    ascii_only: bool = False,
    terminal_width: int | None = None,
) -> str:
    """Render an adaptive statusline for the given payload and terminal width."""
    current_time = time.time() if now is None else now
    use_ascii = ascii_only or os.environ.get("BETTER_AGY_ASCII", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    use_color = (not use_ascii) and (not bool(os.environ.get("NO_COLOR", "")))
    width = _resolve_terminal_width(payload, terminal_width)

    model = format_short_model(payload.get("model"))
    branch = resolve_git_branch(_resolve_workspace_dir(payload))
    pct, used_s, max_s = extract_context_metrics(payload)
    q5, q7, is_stale = select_quota_buckets(payload, cached_usage, current_time)

    pct_str = _format_pct_token(pct, use_color)
    q5_s = f"{q5}%" if q5 is not None else "--"
    q7_s = f"{q7}%" if q7 is not None else "--"
    stale_s = "~" if is_stale else ""
    sep = "*" if use_ascii else "·"

    if width >= 100:
        bar = _format_bar(pct, use_ascii)
        head = f"{model} {branch}" if branch else model
        line = (
            f"{head} | CTX [{bar}] {pct_str} ({used_s}/{max_s})"
            f" | 5h {q5_s} {sep} 7d {q7_s}{stale_s}"
        )
    elif width >= 70:
        line = f"{model} | CTX {pct_str} | 5h {q5_s} {sep} 7d {q7_s}{stale_s}"
    else:
        line = f"CTX {pct_str} | 5h {q5_s} 7d {q7_s}{stale_s}"

    if _visible_len(line) > width:
        prefix = f"CTX {pct_str}"
        suffix = f" | 5h {q5_s} 7d {q7_s}{stale_s}"
        remaining = max(0, width - _visible_len(prefix))
        line = f"{prefix}{suffix[:remaining]}"
        if "\x1b[" in line and not line.endswith(_RESET):
            line = f"{line}{_RESET}"

    return line


def _retain_cooldown_lock(lock_path: Path) -> None:
    if not lock_path.exists():
        acquire_lock(lock_path, stale_seconds=_USAGE_LOCK_TTL, timeout_seconds=0.0)


def _extract_usage_buckets(parsed: Any) -> dict[str, dict[str, Any]] | None:
    if not isinstance(parsed, dict):
        return None
    cmd = parsed.get("command")
    if not isinstance(cmd, dict):
        return None
    data = cmd.get("data")
    if not isinstance(data, dict):
        return None
    groups = data.get("groups")
    if not isinstance(groups, list):
        return None
    buckets: dict[str, dict[str, Any]] = {}
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict):
                continue
            bucket_id = bucket.get("id")
            frac = bucket.get("remaining_fraction")
            if isinstance(bucket_id, str) and bucket_id and _is_number(frac):
                entry: dict[str, Any] = {"remaining_fraction": float(frac)}
                if isinstance(bucket.get("reset_time"), str):
                    entry["reset_time"] = bucket["reset_time"]
                buckets[bucket_id] = entry
    return buckets


def refresh_usage_cache(data_dir: Path | None = None) -> int:
    """Query `agy usage --json` and update usage_cache.json; keep lock on failure."""
    target_dir = data_dir or get_data_dir()
    lock_path = target_dir / "usage_refresh.lock"

    try:
        proc = subprocess.run(
            ["agy", "usage", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        parsed = json.loads(proc.stdout) if proc.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        _retain_cooldown_lock(lock_path)
        return 1

    buckets = _extract_usage_buckets(parsed)
    if buckets is None:
        _retain_cooldown_lock(lock_path)
        return 1

    atomic_write_json(
        target_dir / "usage_cache.json",
        {"schema_version": 1, "fetched_at": time.time(), "buckets": buckets},
    )
    release_lock(lock_path)
    return 0


def _maybe_trigger_refresh(
    payload: dict[str, Any],
    cached_usage: dict[str, Any] | None,
    data_dir: Path,
    now: float,
) -> None:
    stdin_quota = payload.get("quota")
    if isinstance(stdin_quota, dict) and len(stdin_quota) > 0:
        return

    if isinstance(cached_usage, dict):
        fetched_at = cached_usage.get("fetched_at")
        if _is_number(fetched_at) and (now - float(fetched_at)) <= _USAGE_CACHE_TTL:
            return

    lock_path = data_dir / "usage_refresh.lock"
    if not acquire_lock(lock_path, stale_seconds=_USAGE_LOCK_TTL, timeout_seconds=0.0):
        return

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    try:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--refresh-usage"],
            **popen_kwargs,
        )
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for statusline rendering and background usage refresh."""
    configure_utf8_stdio()
    args = sys.argv[1:] if argv is None else argv

    if "--refresh-usage" in args:
        try:
            return refresh_usage_cache(get_data_dir())
        except Exception:
            return 1

    try:
        payload = read_stdin_json()
        if not payload:
            sys.stdout.write("")
            return 0

        data_dir = get_data_dir()
        debug_env = os.environ.get("BETTER_AGY_DEBUG_STDIN", "").strip().lower()
        if "--dump-stdin" in args or debug_env in {"1", "true", "yes"}:
            atomic_write_json(data_dir / "last_statusline_stdin.json", payload)

        cached = read_json_safe(data_dir / "usage_cache.json")
        cached_usage = cached if isinstance(cached, dict) else None
        now = time.time()
        _maybe_trigger_refresh(payload, cached_usage, data_dir, now)

        line = render_statusline(payload, cached_usage=cached_usage, now=now)
        sys.stdout.write(f"{line}\n")
        return 0
    except Exception:
        sys.stdout.write("")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
