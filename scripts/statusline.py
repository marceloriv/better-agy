from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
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

_BOLD_PRIMARY = "\x1b[1;38;2;229;231;235m"
_MUTED = "\x1b[38;2;156;163;175m"
_RAIL_EMPTY = "\x1b[38;2;107;114;128m"
_NORMAL = "\x1b[38;2;45;212;191m"
_WARN = "\x1b[38;2;245;158;11m"
_CRIT = "\x1b[38;2;251;113;133m"
_BOLD_NORMAL = "\x1b[1m\x1b[38;2;45;212;191m"
_BOLD_WARN = "\x1b[1m\x1b[38;2;245;158;11m"
_BOLD_CRIT = "\x1b[1m\x1b[38;2;251;113;133m"
_RESET = "\x1b[0m"

_USAGE_CACHE_TTL = 300.0
_USAGE_LOCK_TTL = 30.0
_BAR_WIDTH = 8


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


def _paint(text: str, ansi: str, use_color: bool) -> str:
    return f"{ansi}{text}{_RESET}" if use_color else text


def _truncate_ansi(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    out: list[str] = []
    vis = 0
    pos = 0
    has_ansi = False
    for match in _ANSI_RE.finditer(text):
        chunk = text[pos : match.start()]
        if chunk:
            take = min(len(chunk), limit - vis)
            if take > 0:
                out.append(chunk[:take])
                vis += take
        if vis >= limit:
            break
        out.append(match.group(0))
        has_ansi = True
        pos = match.end()
    else:
        tail = text[pos:]
        if tail and vis < limit:
            out.append(tail[: limit - vis])
    result = "".join(out)
    if has_ansi and not result.endswith(_RESET):
        result = f"{result}{_RESET}"
    return result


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


def _extract_reset_seconds(entry: Any, now: float) -> int | None:
    if not isinstance(entry, dict) or entry.get("disabled") is True:
        return None
    raw_sec = entry.get("reset_in_seconds")
    if _is_number(raw_sec):
        secs = int(raw_sec)
        return secs if secs > 0 else None
    raw_time = entry.get("reset_time")
    if isinstance(raw_time, str) and raw_time.strip():
        try:
            dt = datetime.fromisoformat(raw_time.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        secs = max(0, int(dt.timestamp() - now))
        return secs if secs > 0 else None
    return None


def _format_countdown(seconds: int | None) -> str | None:
    if seconds is None or seconds <= 0:
        return None
    hours, rem = divmod(seconds, 3600)
    mins = rem // 60
    if hours > 0:
        return f"{hours}h {mins}m"
    if mins > 0:
        return f"{mins}m"
    return f"{seconds}s"


def _resolve_quota_details(
    payload: dict[str, Any],
    cached_usage: dict[str, Any] | None,
    now: float,
) -> tuple[int | None, int | None, bool, int | None]:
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
        return (None, None, False, None)

    return (
        _bucket_remaining_pct(buckets, key_5h),
        _bucket_remaining_pct(buckets, key_7d),
        is_stale,
        _extract_reset_seconds(buckets.get(key_5h), now),
    )


def select_quota_buckets(
    payload: dict[str, Any],
    cached_usage: dict[str, Any] | None,
    now: float,
) -> tuple[int | None, int | None, bool]:
    """Select 5h/weekly remaining percentages and staleness for active model."""
    q5, q7, is_stale, _ = _resolve_quota_details(payload, cached_usage, now)
    return (q5, q7, is_stale)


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


def _ctx_threshold_colors(pct: float) -> tuple[str, str, bool]:
    if pct > 85.0:
        return (_CRIT, _BOLD_CRIT, True)
    if pct >= 60.0:
        return (_WARN, _BOLD_WARN, False)
    return (_NORMAL, _BOLD_NORMAL, False)


def _q5_threshold_colors(q5: int | None) -> tuple[str, str, bool]:
    if q5 is None:
        return (_MUTED, _MUTED, False)
    if q5 < 15:
        return (_CRIT, _BOLD_CRIT, True)
    if q5 <= 40:
        return (_WARN, _BOLD_WARN, False)
    return (_NORMAL, _BOLD_NORMAL, False)


def _format_bar(
    pct: float,
    ascii_only: bool,
    fill_color: str = _NORMAL,
    use_color: bool = False,
) -> str:
    clamped = max(0.0, min(100.0, pct))
    filled = round((clamped / 100.0) * _BAR_WIDTH)
    empty = _BAR_WIDTH - filled
    fill_ch = "=" if ascii_only else "━"
    empty_ch = "-" if ascii_only else "─"
    filled_s = _paint(fill_ch * filled, fill_color, use_color) if filled else ""
    empty_s = _paint(empty_ch * empty, _RAIL_EMPTY, use_color) if empty else ""
    return f"{filled_s}{empty_s}"


def render_statusline(
    payload: dict[str, Any],
    cached_usage: dict[str, Any] | None = None,
    now: float | None = None,
    ascii_only: bool = False,
    terminal_width: int | None = None,
    narrator_enabled: bool = False,
) -> str:
    """Render an adaptive TrueColor statusline for the given payload and terminal width."""
    current_time = time.time() if now is None else now
    use_ascii = ascii_only or os.environ.get("BETTER_AGY_ASCII", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    use_color = not bool(os.environ.get("NO_COLOR", ""))
    width = _resolve_terminal_width(payload, terminal_width)

    model = format_short_model(payload.get("model"))
    branch = resolve_git_branch(_resolve_workspace_dir(payload))
    pct, used_s, max_s = extract_context_metrics(payload)
    q5, q7, is_stale, reset_5h_secs = _resolve_quota_details(
        payload, cached_usage, current_time
    )

    sep = f" {_paint('|' if use_ascii else '·', _MUTED, use_color)} "
    model_s = _paint(model, _BOLD_PRIMARY, use_color)
    branch_s = _paint(branch, _MUTED, use_color) if branch else ""

    ctx_rail_c, ctx_pct_c, ctx_crit = _ctx_threshold_colors(pct)
    ctx_label = _paint("ctx", _MUTED, use_color)
    ctx_bar = _format_bar(pct, use_ascii, fill_color=ctx_rail_c, use_color=use_color)
    ctx_pct_s = _paint(f"{round(pct)}%{'!' if ctx_crit else ''}", ctx_pct_c, use_color)
    tokens_s = _paint(f"({used_s}/{max_s})", _MUTED, use_color)

    q5_rail_c, q5_pct_c, q5_crit = _q5_threshold_colors(q5)
    q5_label = _paint("5h", _MUTED, use_color)
    q5_bar = _format_bar(
        float(q5) if q5 is not None else 0.0,
        use_ascii,
        fill_color=q5_rail_c,
        use_color=use_color,
    )
    q5_val = f"{q5}%{'!' if q5_crit else ''}" if q5 is not None else "--"
    q5_pct_s = _paint(q5_val, q5_pct_c, use_color)

    countdown = _format_countdown(reset_5h_secs)
    reset_s = (
        f" {_paint(('R ' if use_ascii else '↻ ') + countdown, _MUTED, use_color)}"
        if countdown
        else ""
    )

    q7_label = _paint("7d", _MUTED, use_color)
    q7_val = (
        _paint(f"{q7}%", _BOLD_PRIMARY, use_color)
        if q7 is not None
        else _paint("--", _MUTED, use_color)
    )
    stale_s = _paint("~", _MUTED, use_color) if is_stale else ""
    q7_part = f"{q7_label} {q7_val}{stale_s}"

    if narrator_enabled:
        narrator_s = _paint("narrator:on" if use_ascii else "● narrator on", _NORMAL, use_color)
    else:
        narrator_s = _paint("narrator:off" if use_ascii else "○ narrator off", _MUTED, use_color)

    if width >= 110:
        left_parts = [model_s]
        if branch_s:
            left_parts.append(branch_s)
        left_parts.append(f"{ctx_label} {ctx_bar} {ctx_pct_s} {tokens_s}")
        left = sep.join(left_parts)
        right = sep.join([f"{q5_label} {q5_bar} {q5_pct_s}{reset_s}", q7_part, narrator_s])
        line = f"{left}  {right}"
    elif width >= 80:
        left = f"{model_s}{sep}{ctx_label} {ctx_bar} {ctx_pct_s}"
        right = sep.join([f"{q5_label} {q5_pct_s}{reset_s}", q7_part, narrator_s])
        line = f"{left}  {right}"
    else:
        line = sep.join([f"{ctx_label} {ctx_pct_s}", f"{q5_label} {q5_pct_s}", q7_part])

    cap = max(20, width - 2)
    if _visible_len(line) > cap:
        line = _truncate_ansi(line, cap)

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
                if _is_number(bucket.get("reset_in_seconds")):
                    entry["reset_in_seconds"] = int(bucket["reset_in_seconds"])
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
        narrator_state = read_json_safe(data_dir / "narrator_state.json")
        narrator_enabled = isinstance(narrator_state, dict) and narrator_state.get("enabled") is True
        now = time.time()
        _maybe_trigger_refresh(payload, cached_usage, data_dir, now)

        line = render_statusline(
            payload,
            cached_usage=cached_usage,
            now=now,
            narrator_enabled=narrator_enabled,
        )
        sys.stdout.write(f"{line}\n")
        return 0
    except Exception:
        sys.stdout.write("")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
