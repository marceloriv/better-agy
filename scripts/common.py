from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

_MIGRATABLE_FILES = (
    "python_path",
    "config.json",
    "narrator_state.json",
    "settings_backup.json",
)


def configure_utf8_stdio() -> None:
    """Reconfigure stdio streams to UTF-8 when the stream supports it."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def get_plugin_root() -> Path:
    """Return the root directory of the plugin."""
    return Path(__file__).resolve().parent.parent


def get_os_cache_dir() -> Path:
    """Return the platform-specific cache directory for better-agy."""
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / "better-agy"
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg_cache) if xdg_cache else Path.home() / ".cache"
    return base / "better-agy"


def _same_path(left: Path, right: Path) -> bool:
    try:
        return left.resolve() == right.resolve()
    except OSError:
        return left == right


def _persist_pointer_and_migrate(target: Path) -> None:
    cache_dir = get_os_cache_dir()
    pointer = cache_dir / "plugin_data_dir"
    try:
        try:
            current = pointer.read_text(encoding="utf-8").strip() if pointer.is_file() else ""
        except (OSError, UnicodeDecodeError):
            current = ""
        if current != str(target):
            atomic_write_text(pointer, f"{target}\n")
    except OSError:
        pass

    if _same_path(cache_dir, target):
        return

    for name in _MIGRATABLE_FILES:
        src = cache_dir / name
        dst = target / name
        try:
            if src.is_file() and not dst.exists():
                shutil.copy2(src, dst)
        except OSError:
            pass


def get_data_dir() -> Path:
    """Resolve and create the canonical data directory without split-brain."""
    explicit = os.environ.get("BETTER_AGY_DATA_DIR", "").strip()
    if explicit:
        target = Path(explicit)
        target.mkdir(parents=True, exist_ok=True)
        return target

    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        target = Path(plugin_data)
        target.mkdir(parents=True, exist_ok=True)
        _persist_pointer_and_migrate(target)
        return target

    cache_dir = get_os_cache_dir()
    pointer = cache_dir / "plugin_data_dir"
    try:
        if pointer.is_file():
            pointed = pointer.read_text(encoding="utf-8").strip()
            if pointed:
                target = Path(pointed)
                target.mkdir(parents=True, exist_ok=True)
                return target
    except (OSError, UnicodeDecodeError):
        pass

    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def read_json_safe(path: Path, default: Any = None) -> Any:
    """Read and parse a JSON file, returning default on missing or invalid data."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return default


def atomic_write_text(path: Path, text: str) -> None:
    """Write UTF-8 text atomically via a sibling temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    """Serialize data as UTF-8 JSON and write it atomically."""
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def repo_hash(repo_root: Path) -> str:
    """Return a 16-character SHA-256 hex digest of the canonical repository path."""
    canonical = str(Path(repo_root).resolve())
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def acquire_lock(
    lock_path: Path,
    stale_seconds: float = 10.0,
    timeout_seconds: float = 0.25,
) -> bool:
    """Acquire an atomic O_EXCL lock file, reclaiming stale locks by mtime."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    reclaimed = False

    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                stat = lock_path.stat()
            except FileNotFoundError:
                continue
            except OSError:
                return False

            if not reclaimed and (time.time() - stat.st_mtime) > stale_seconds:
                try:
                    lock_path.unlink(missing_ok=True)
                    reclaimed = True
                    continue
                except OSError:
                    pass

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.02, remaining))
        except OSError:
            return False
        else:
            try:
                os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            finally:
                os.close(fd)
            return True


def release_lock(lock_path: Path) -> None:
    """Release a lock file if it exists."""
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def append_bounded_log(log_path: Path, line: str, max_bytes: int = 262144) -> None:
    """Append a UTF-8 log line while keeping total file size within max_bytes."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if max_bytes <= 0:
        atomic_write_text(log_path, "")
        return

    entry = line if line.endswith("\n") else f"{line}\n"
    entry_bytes = entry.encode("utf-8")
    existing_size = log_path.stat().st_size if log_path.is_file() else 0

    if existing_size + len(entry_bytes) <= max_bytes:
        with log_path.open("ab") as handle:
            handle.write(entry_bytes)
        return

    if len(entry_bytes) > max_bytes:
        if max_bytes == 1:
            atomic_write_text(log_path, "\n")
            return
        trimmed = (
            entry.rstrip("\r\n")
            .encode("utf-8")[: max_bytes - 1]
            .decode("utf-8", errors="ignore")
        )
        atomic_write_text(log_path, f"{trimmed}\n")
        return

    existing_text = (
        log_path.read_text(encoding="utf-8", errors="replace")
        if log_path.is_file()
        else ""
    )
    if existing_text and not existing_text.endswith("\n"):
        existing_text += "\n"
    lines = existing_text.splitlines(keepends=True)
    lines.append(entry)

    kept: list[str] = []
    total = 0
    for item in reversed(lines):
        item_size = len(item.encode("utf-8"))
        if total + item_size > max_bytes:
            break
        kept.append(item)
        total += item_size
    kept.reverse()
    atomic_write_text(log_path, "".join(kept))


def read_stdin_json() -> dict[str, Any]:
    """Read JSON from stdin and return a dict, failing open to {} on errors."""
    try:
        raw = sys.stdin.read()
    except (OSError, ValueError):
        return {}
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
