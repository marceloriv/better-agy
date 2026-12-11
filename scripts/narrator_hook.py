from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from common import (  # noqa: E402
    append_bounded_log,
    atomic_write_json,
    configure_utf8_stdio,
    get_data_dir,
    read_json_safe,
    read_stdin_json,
)
from narrator_toggle import get_narrator_enabled  # noqa: E402

RUNTIME_FILENAME = "narrator_runtime.json"
LOG_FILENAME = "narrator.log"
COOLDOWN_SECONDS = 3.0

_POWERSHELL_SPEAK_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
    "$t = [Console]::In.ReadToEnd(); "
    "if ($t) { (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($t) }"
)

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```|```[\s\S]*$")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_PATH_WIN_RE = re.compile(
    r"(?<![\w\\])[A-Za-z]:[\\/][^\s,;:\"'()\[\]<>]*[^\s.,;:!?\"'()\[\]<>]|(?<![\w\\])[A-Za-z]:[\\/]"
)
_PATH_HOME_RE = re.compile(
    r"(?<!\w)~[/\\][^\s,;:\"'()\[\]<>]*[^\s.,;:!?\"'()\[\]<>]|(?<!\w)~[/\\]"
)
_PATH_ROOT_RE = re.compile(
    r"(?<![\w/\\])/[^\s,;:\"'()\[\]<>]*[^\s.,;:!?\"'()\[\]<>]"
)
_PATH_MULTI_SEP_RE = re.compile(
    r"(?<![\w/\\])[^\s/\\,;:\"'()\[\]<>]+(?:[/\\][^\s/\\,;:\"'()\[\]<>]+)+[/\\][^\s/\\,;:\"'()\[\]<>]*[^\s.,;:!?\"'()\[\]<>]"
)
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_QUOTE_RE = re.compile(r"^\s{0,3}>\s?", re.MULTILINE)
_MD_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.MULTILINE)
_MD_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|~~)")
_MD_EDGE_UNDERSCORE_RE = re.compile(r"(?<!\w)_|_(?!\w)")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_MULTI_SPACE_RE = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,!?;:])")
_REPEATED_SEP_RE = re.compile(r"([,;:])(?:\s*[,;:])+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item["text"].strip()
            for item in content
            if isinstance(item, dict)
            and isinstance(item.get("text"), str)
            and item["text"].strip()
        ]
        return "\n".join(parts)
    return ""


def extract_planner_text_from_lines(lines: list[str]) -> str:
    """Return the latest MODEL PLANNER_RESPONSE text from JSONL transcript lines."""
    for line in reversed(lines):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        if record.get("source") != "MODEL" or record.get("type") != "PLANNER_RESPONSE":
            continue
        text = _extract_content_text(record.get("content"))
        if text:
            return text
    return ""


def extract_last_planner_text(
    transcript_path: Path,
    last_offset: int = 0,
    chunk_size: int = 65536,
) -> tuple[str, int]:
    """Read backward in chunks down to last_offset and return (planner_text, file_size)."""
    if chunk_size <= 0:
        chunk_size = 65536

    try:
        file_size = transcript_path.stat().st_size
    except OSError:
        return ("", 0)

    if last_offset < 0 or file_size < last_offset:
        last_offset = 0
    if file_size == 0 or file_size == last_offset:
        return ("", file_size)

    pos = file_size
    carry = b""
    try:
        with transcript_path.open("rb") as handle:
            while pos > last_offset:
                chunk_start = max(last_offset, pos - chunk_size)
                handle.seek(chunk_start)
                raw_chunk = handle.read(pos - chunk_start)
                buf = raw_chunk + carry

                if chunk_start > last_offset:
                    nl_idx = buf.find(b"\n")
                    if nl_idx == -1:
                        carry = buf
                        pos = chunk_start
                        continue
                    carry = buf[: nl_idx + 1]
                    complete_bytes = buf[nl_idx + 1 :]
                else:
                    carry = b""
                    complete_bytes = buf

                if complete_bytes:
                    decoded = complete_bytes.decode("utf-8", errors="replace")
                    found = extract_planner_text_from_lines(decoded.splitlines())
                    if found:
                        return (found, file_size)
                pos = chunk_start
    except OSError:
        return ("", file_size)

    return ("", file_size)


def sanitize_for_speech(raw_text: str, max_chars: int = 200) -> str:
    """Strip code, markdown, URLs, paths, and control chars; keep <=2 sentences and <=max_chars."""
    if not isinstance(raw_text, str) or not raw_text or max_chars <= 0:
        return ""

    text = _FENCED_CODE_RE.sub(" ", raw_text)
    text = _INLINE_CODE_RE.sub(" ", text)
    text = _MD_IMAGE_RE.sub(r" \1 ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _URL_RE.sub(" ", text)
    text = _PATH_WIN_RE.sub(" ", text)
    text = _PATH_HOME_RE.sub(" ", text)
    text = _PATH_ROOT_RE.sub(" ", text)
    text = _PATH_MULTI_SEP_RE.sub(" ", text)
    text = _MD_HEADING_RE.sub("", text)
    text = _MD_QUOTE_RE.sub("", text)
    text = _MD_LIST_RE.sub("", text)
    text = _MD_HR_RE.sub(" ", text)
    text = _MD_EMPHASIS_RE.sub("", text)
    text = _MD_EDGE_UNDERSCORE_RE.sub("", text)

    text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = _CONTROL_CHARS_RE.sub("", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    text = _REPEATED_SEP_RE.sub(r"\1", text)
    text = text.lstrip(",;: ").strip()
    if not text:
        return ""

    sentences = [part.strip() for part in _SENTENCE_SPLIT_RE.split(text) if part.strip()]
    selected = " ".join(sentences[:2]) if sentences else text

    if len(selected) <= max_chars:
        return selected

    truncated = selected[:max_chars]
    if not selected[max_chars].isspace():
        last_space = truncated.rfind(" ")
        if last_space > 0:
            truncated = truncated[:last_space]
    return truncated.rstrip()


def build_tts_command(
    platform_name: str,
    text: str,
    wsl_distro: str | None = None,
) -> tuple[list[str], bytes | None] | None:
    """Build a platform-appropriate detached TTS command and optional UTF-8 stdin payload."""
    if not text or not text.strip():
        return None

    plat = platform_name.lower()
    if plat in {"win32", "windows"} or bool(wsl_distro):
        cmd = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _POWERSHELL_SPEAK_SCRIPT,
        ]
        return (cmd, text.encode("utf-8"))

    if plat == "darwin":
        return (["say", "--", text], None)

    if plat == "linux":
        for exe in ("spd-say", "espeak-ng"):
            if shutil.which(exe):
                return ([exe, "--", text], None)
        return None

    return None


def _spawn_tts(text: str) -> bool:
    spec = build_tts_command(sys.platform, text, os.environ.get("WSL_DISTRO_NAME"))
    if spec is None:
        return False

    cmd, stdin_bytes = spec
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "shell": False,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except OSError:
        return False

    if stdin_bytes is not None and proc.stdin is not None:
        try:
            proc.stdin.write(stdin_bytes)
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    return True


def _load_runtime(runtime_path: Path) -> tuple[float, dict[str, int]]:
    raw = read_json_safe(runtime_path, {})
    if not isinstance(raw, dict):
        return (0.0, {})

    raw_last = raw.get("last_spoken_at")
    last_spoken = (
        float(raw_last)
        if isinstance(raw_last, (int, float)) and not isinstance(raw_last, bool)
        else 0.0
    )

    raw_offsets = raw.get("offsets")
    offsets: dict[str, int] = {}
    if isinstance(raw_offsets, dict):
        for key, value in raw_offsets.items():
            if (
                isinstance(key, str)
                and isinstance(value, int)
                and not isinstance(value, bool)
                and value >= 0
            ):
                offsets[key] = value

    return (last_spoken, offsets)


def _save_runtime(runtime_path: Path, last_spoken_at: float, offsets: dict[str, int]) -> None:
    atomic_write_json(
        runtime_path,
        {
            "schema_version": 1,
            "last_spoken_at": float(last_spoken_at),
            "offsets": offsets,
        },
    )


def process_stop_event(
    payload: dict[str, Any],
    data_dir: Path | None = None,
    now: float | None = None,
    spawn_tts: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Process a Stop hook payload, enforcing gates, tail-seek, cooldown, and TTS logging."""
    if not isinstance(payload, dict):
        return {}

    event_name = (
        payload.get("hook_event_name")
        or payload.get("event")
        or payload.get("hookEventName")
    )
    if event_name and (not isinstance(event_name, str) or event_name != "Stop"):
        return {}

    if (
        payload.get("continuationActive")
        or payload.get("continuation_active")
        or payload.get("stop_hook_active")
        or payload.get("stopHookActive")
    ):
        return {}

    termination_reason = (
        payload.get("terminationReason") or payload.get("termination_reason")
    )
    if termination_reason in {"USER_CANCELED", "ERROR"}:
        return {}

    target_dir = data_dir if data_dir is not None else get_data_dir()
    if not get_narrator_enabled(target_dir):
        return {}

    transcript_raw = payload.get("transcriptPath") or payload.get("transcript_path")
    if not isinstance(transcript_raw, str) or not transcript_raw.strip():
        return {}

    transcript_path = Path(transcript_raw)
    transcript_key = str(transcript_path)
    runtime_path = target_dir / RUNTIME_FILENAME
    last_spoken_at, offsets = _load_runtime(runtime_path)

    raw_text, new_offset = extract_last_planner_text(
        transcript_path,
        last_offset=offsets.get(transcript_key, 0),
    )
    offsets = {transcript_key: new_offset}  # keep only the current transcript

    spoken_text = sanitize_for_speech(raw_text)
    if not spoken_text:
        _save_runtime(runtime_path, last_spoken_at, offsets)
        return {}

    current_now = time.time() if now is None else float(now)
    iso_ts = datetime.fromtimestamp(current_now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log_path = target_dir / LOG_FILENAME

    if last_spoken_at > 0.0 and (current_now - last_spoken_at) < COOLDOWN_SECONDS:
        _save_runtime(runtime_path, last_spoken_at, offsets)
        append_bounded_log(log_path, f"{iso_ts} [cooldown] {spoken_text}\n")
        return {}

    spawner = spawn_tts if spawn_tts is not None else _spawn_tts
    if spawner(spoken_text) is False:
        _save_runtime(runtime_path, last_spoken_at, offsets)
        append_bounded_log(log_path, f"{iso_ts} [no-tts] {spoken_text}\n")
        return {}

    _save_runtime(runtime_path, current_now, offsets)
    append_bounded_log(log_path, f"{iso_ts} [spoken] {spoken_text}\n")
    return {}


def main(argv: list[str] | None = None) -> int:
    """Fail-open CLI entrypoint for the Stop narrator hook."""
    configure_utf8_stdio()
    _ = argv
    result: dict[str, Any] = {}
    try:
        payload = read_stdin_json()
        if payload:
            result = process_stop_event(payload)
    except Exception:
        result = {}
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
