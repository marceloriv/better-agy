from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from common import (  # noqa: E402
    atomic_write_json,
    configure_utf8_stdio,
    get_data_dir,
    read_json_safe,
)

STATE_FILENAME = "narrator_state.json"


def get_narrator_enabled(data_dir: Path | None = None) -> bool:
    """Return whether the turn-end narrator is enabled, defaulting to False."""
    target_dir = data_dir if data_dir is not None else get_data_dir()
    state = read_json_safe(target_dir / STATE_FILENAME)
    return isinstance(state, dict) and state.get("enabled") is True


def set_narrator_enabled(enabled: bool, data_dir: Path | None = None) -> dict[str, Any]:
    """Persist narrator enabled state to narrator_state.json and return the record."""
    target_dir = data_dir if data_dir is not None else get_data_dir()
    payload: dict[str, Any] = {"schema_version": 1, "enabled": bool(enabled)}
    atomic_write_json(target_dir / STATE_FILENAME, payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for toggling or inspecting narrator state."""
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Enable, disable, or inspect the better-agy turn-end narrator."
    )
    parser.add_argument(
        "action",
        nargs="?",
        choices=("on", "off", "status"),
        default="status",
        help="Narrator action (on, off, or status).",
    )
    args = parser.parse_args(argv)
    data_dir = get_data_dir()

    if args.action == "on":
        set_narrator_enabled(True, data_dir)
        sys.stdout.write("narrator: on\n")
        return 0
    if args.action == "off":
        set_narrator_enabled(False, data_dir)
        sys.stdout.write("narrator: off\n")
        return 0

    enabled = get_narrator_enabled(data_dir)
    sys.stdout.write(f"narrator: {'on' if enabled else 'off'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
