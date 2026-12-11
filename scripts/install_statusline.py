from __future__ import annotations

import argparse
import copy
import ctypes
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from common import (  # noqa: E402
    atomic_write_json,
    atomic_write_text,
    configure_utf8_stdio,
    get_data_dir,
    get_plugin_root,
    read_json_safe,
)

DEFAULT_SETTINGS_PATH = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"

_FORBIDDEN_PYTHON_CHARS = frozenset("\"'%&|;<>^!$`\r\n\0\t")


def resolve_base_python() -> str:
    """Return the base Python executable, avoiding virtualenv wrapper shims."""
    base = getattr(sys, "_base_executable", None) or sys.executable
    return str(base)


def _to_win_short_path(path_str: str) -> str:
    if not any(ch.isspace() for ch in path_str):
        return path_str
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        raise ValueError(f"Cannot convert Windows path with spaces on this platform: {path_str}")
    get_short = windll.kernel32.GetShortPathNameW
    needed = get_short(path_str, None, 0)
    if not needed:
        raise ValueError(f"Path contains spaces and has no 8.3 short path: {path_str}")
    buf = ctypes.create_unicode_buffer(needed)
    written = get_short(path_str, buf, needed)
    short = buf.value if written else ""
    if not short or any(ch.isspace() for ch in short):
        raise ValueError(f"Path contains spaces and could not be shortened: {path_str}")
    return short


def build_statusline_command(python_exe: str, script_path: Path) -> str:
    """Build an OS-safe command string for Antigravity CLI statusLine."""
    if os.name == "nt":
        py = _to_win_short_path(python_exe)
        script = _to_win_short_path(str(script_path))
        return f"{py} {script}"
    return f"{shlex.quote(python_exe)} {shlex.quote(script_path.as_posix())}"


def _load_settings_dict(settings_path: Path) -> dict[str, Any]:
    if not settings_path.is_file():
        return {}
    loaded = read_json_safe(settings_path)
    if not isinstance(loaded, dict):
        raise ValueError(f"Settings file is not a valid JSON object: {settings_path}")
    return dict(loaded)


def _is_better_agy_statusline(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    cmd = value.get("command")
    if not isinstance(cmd, str):
        return False
    lowered = cmd.lower()
    return "better-agy" in lowered or "statusline.py" in lowered


def install_statusline(
    settings_path: Path,
    backup_dir: Path,
    python_exe: str | None = None,
) -> dict[str, Any]:
    """Install the adaptive statusline into settings.json with a write-once backup."""
    settings = _load_settings_dict(settings_path)

    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / "settings_backup.json"
    if not backup_path.exists():
        had_status_line = "statusLine" in settings
        previous_status_line = (
            copy.deepcopy(settings["statusLine"]) if had_status_line else None
        )
        atomic_write_json(
            backup_path,
            {
                "schema_version": 1,
                "had_status_line": had_status_line,
                "previous_status_line": previous_status_line,
            },
        )

    exe = python_exe if python_exe is not None else resolve_base_python()
    script_path = get_plugin_root() / "scripts" / "statusline.py"
    settings["statusLine"] = {
        "type": "command",
        "command": build_statusline_command(exe, script_path),
        "enabled": True,
        "stack_with_default": True,
    }
    atomic_write_json(settings_path, settings)
    return settings


def uninstall_statusline(settings_path: Path, backup_dir: Path) -> dict[str, Any]:
    """Restore statusLine from backup while preserving post-install settings edits."""
    if not settings_path.is_file():
        return {}

    settings = _load_settings_dict(settings_path)
    backup_path = backup_dir / "settings_backup.json"
    if backup_path.is_file():
        backup = read_json_safe(backup_path)
        if isinstance(backup, dict) and "had_status_line" in backup:
            if backup.get("had_status_line"):
                settings["statusLine"] = copy.deepcopy(backup.get("previous_status_line"))
            else:
                settings.pop("statusLine", None)
            atomic_write_json(settings_path, settings)
            try:
                backup_path.unlink(missing_ok=True)
            except OSError:
                pass
            return settings

    if _is_better_agy_statusline(settings.get("statusLine")):
        settings.pop("statusLine", None)
        atomic_write_json(settings_path, settings)
    return settings


def _validate_python_candidate(python_cmd: str) -> Path:
    raw = python_cmd.strip()
    if not raw:
        raise ValueError("Python command must not be empty.")
    if any(ch in _FORBIDDEN_PYTHON_CHARS or ord(ch) < 32 for ch in raw):
        raise ValueError("Python command contains disallowed characters.")

    direct_path = Path(raw)
    if direct_path.is_file():
        try:
            resolved = direct_path.resolve()
        except OSError as exc:
            raise ValueError(f"Failed to resolve Python path {raw}: {exc}") from exc
    else:
        if any(ch.isspace() for ch in raw):
            raise ValueError("Python command must be a single executable path or name.")
        if "/" in raw or "\\" in raw:
            raise ValueError(f"Python executable not found: {raw}")
        found = shutil.which(raw)
        if not found:
            raise ValueError(f"Python executable not found on PATH: {raw}")
        if any(ch in _FORBIDDEN_PYTHON_CHARS or ord(ch) < 32 for ch in found):
            raise ValueError("Resolved Python path contains disallowed characters.")
        try:
            resolved = Path(found).resolve()
        except OSError as exc:
            raise ValueError(f"Failed to resolve Python path {found}: {exc}") from exc

    if any(ch in _FORBIDDEN_PYTHON_CHARS or ord(ch) < 32 for ch in str(resolved)):
        raise ValueError("Resolved Python path contains disallowed characters.")

    if not resolved.is_file():
        raise ValueError(f"Python path is not a regular file: {resolved}")
    if os.name == "nt" and "microsoft\\windowsapps" in str(resolved).lower():
        raise ValueError(f"WindowsApps Python alias is not supported: {resolved}")
    if os.name != "nt" and not os.access(resolved, os.X_OK):
        raise ValueError(f"Python path is not executable: {resolved}")

    try:
        proc = subprocess.run(
            [
                str(resolved),
                "-c",
                "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Failed to execute Python candidate {resolved}: {exc}") from exc

    if proc.returncode != 0:
        raise ValueError(f"Python candidate must be version 3.10 or newer: {resolved}")

    return resolved


def set_python_override(python_cmd: str, data_dir: Path | None = None) -> Path:
    """Validate and persist a Python >= 3.10 override to python_path and config.json."""
    resolved = _validate_python_candidate(python_cmd)
    resolved_str = str(resolved)
    target_dir = data_dir if data_dir is not None else get_data_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    atomic_write_text(target_dir / "python_path", f"{resolved_str}\n")

    config_path = target_dir / "config.json"
    existing_cfg = read_json_safe(config_path, {})
    cfg = dict(existing_cfg) if isinstance(existing_cfg, dict) else {}
    cfg["schema_version"] = 1
    cfg["python_path"] = resolved_str
    atomic_write_json(config_path, cfg)
    return resolved


def _print_status(settings_path: Path, data_dir: Path) -> None:
    settings = read_json_safe(settings_path, {}) if settings_path.is_file() else {}
    sl = settings.get("statusLine") if isinstance(settings, dict) else None
    installed = _is_better_agy_statusline(sl)
    py_override_file = data_dir / "python_path"
    py_override = (
        py_override_file.read_text(encoding="utf-8").strip()
        if py_override_file.is_file()
        else ""
    )
    backup_exists = (data_dir / "settings_backup.json").is_file()
    sys.stdout.write(
        f"statusline={'installed' if installed else 'not installed'}\n"
        f"settings={settings_path}\n"
        f"data_dir={data_dir}\n"
        f"backup={'present' if backup_exists else 'absent'}\n"
        f"python_override={py_override or 'none'}\n"
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for installing, uninstalling, checking status, and setting Python."""
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Install or manage the better-agy statusline and Python path override."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--install", action="store_true", help="Install statusLine into settings.json")
    group.add_argument("--uninstall", action="store_true", help="Restore statusLine from backup")
    group.add_argument("--status", action="store_true", help="Show current installation status")
    group.add_argument("--set-python", metavar="CMD", help="Set validated Python >= 3.10 override")
    parser.add_argument(
        "--settings",
        type=Path,
        default=DEFAULT_SETTINGS_PATH,
        help="Path to Antigravity CLI settings.json",
    )

    args = parser.parse_args(argv)
    data_dir = get_data_dir()

    try:
        if args.install:
            install_statusline(args.settings, data_dir)
            sys.stdout.write(f"Installed better-agy statusline in {args.settings}\n")
            return 0
        if args.uninstall:
            uninstall_statusline(args.settings, data_dir)
            sys.stdout.write(f"Uninstalled better-agy statusline from {args.settings}\n")
            return 0
        if args.status:
            _print_status(args.settings, data_dir)
            return 0
        if args.set_python is not None:
            resolved = set_python_override(args.set_python, data_dir)
            sys.stdout.write(f"Saved Python override: {resolved}\n")
            return 0
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
