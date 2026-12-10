from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from common import (  # noqa: E402
    acquire_lock,
    atomic_write_text,
    configure_utf8_stdio,
    get_data_dir,
    release_lock,
    repo_hash,
)
from timeline_hook import (  # noqa: E402
    DEFAULT_RETENTION_DAYS,
    DEFAULT_RETENTION_KEEP,
    _git_env,
    _has_symlink_component,
    _parse_timestamp,
    _read_jsonl_entries,
    _run_git,
    capture_snapshot,
    filter_snapshot_paths,
    get_timeline_paths,
    prune_snapshots,
    resolve_repo_root,
)


def _timeline_base_dir(data_dir: Path, repo_root: Path) -> Path:
    return data_dir / "timeline" / repo_hash(repo_root)


def _session_jsonl_targets(
    repo_root: Path,
    data_dir: Path,
    session_id: str | None = None,
) -> list[Path]:
    paths = get_timeline_paths(data_dir, repo_root, session_id or "default")
    if session_id is not None:
        return [paths["jsonl_file"]] if paths["jsonl_file"].is_file() else []
    sessions_dir = paths["sessions_dir"]
    if not sessions_dir.is_dir():
        return []
    return sorted(sessions_dir.glob("*.jsonl"))


def find_snapshot(
    repo_root: Path,
    data_dir: Path,
    snapshot_id: str,
    session_id: str | None = None,
) -> tuple[dict[str, Any], Path]:
    """Find a snapshot entry and its JSONL path by ID in one or all sessions."""
    for jsonl_path in _session_jsonl_targets(repo_root, data_dir, session_id=session_id):
        for entry in _read_jsonl_entries(jsonl_path):
            if entry.get("id") == snapshot_id:
                return (entry, jsonl_path)
    raise KeyError(f"Snapshot not found: {snapshot_id}")


def list_snapshots(
    repo_root: Path,
    data_dir: Path,
    session_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return snapshots sorted newest-first, bounded by limit."""
    if limit <= 0:
        return []
    entries: list[dict[str, Any]] = []
    for jsonl_path in _session_jsonl_targets(repo_root, data_dir, session_id=session_id):
        entries.extend(_read_jsonl_entries(jsonl_path))

    entries.sort(
        key=lambda item: (
            _parse_timestamp(item.get("timestamp")) or 0.0,
            int(item.get("seq", 0)),
        ),
        reverse=True,
    )
    return entries[:limit]


def show_snapshot(
    repo_root: Path,
    data_dir: Path,
    snapshot_id: str,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Return metadata record for a single snapshot ID."""
    entry, _ = find_snapshot(repo_root, data_dir, snapshot_id, session_id=session_id)
    return dict(entry)


def _list_filtered_working_tree_paths(git_dir: Path, repo_root: Path) -> list[str]:
    """List current working-tree files filtered by snapshot safety rules without writing to repo.git."""
    with tempfile.TemporaryDirectory(prefix="better-agy-ls-") as tmpdir:
        temp_idx = Path(tmpdir) / "empty-index"
        ls_proc = _run_git(
            git_dir,
            ["ls-files", "--others", "--exclude-standard", "-z"],
            work_tree=repo_root,
            index_file=temp_idx,
            cwd=repo_root,
        )
    raw_paths = [
        chunk.decode("utf-8", errors="surrogateescape")
        for chunk in ls_proc.stdout.split(b"\x00")
        if chunk
    ]
    return filter_snapshot_paths(raw_paths, repo_root)


def _ls_tree_paths(git_dir: Path, tree_sha: str) -> set[str]:
    proc = _run_git(git_dir, ["ls-tree", "-r", "--name-only", "-z", tree_sha])
    return {
        chunk.decode("utf-8", errors="surrogateescape")
        for chunk in proc.stdout.split(b"\x00")
        if chunk
    }


def diff_snapshot(
    repo_root: Path,
    data_dir: Path,
    snapshot_id: str,
    target: str = "working-tree",
    session_id: str | None = None,
) -> str:
    """Return unified diff from snapshot_id to working-tree or another snapshot ID."""
    entry, jsonl_path = find_snapshot(
        repo_root, data_dir, snapshot_id, session_id=session_id
    )
    snap_session_id = str(entry.get("session_id") or session_id or jsonl_path.stem)
    paths = get_timeline_paths(data_dir, repo_root, snap_session_id)
    git_dir = paths["git_dir"]
    base_tree = str(entry["tree_sha"])

    if target != "working-tree":
        target_entry, _ = find_snapshot(
            repo_root, data_dir, target, session_id=session_id
        )
        target_tree = str(target_entry["tree_sha"])
        diff_proc = _run_git(
            git_dir,
            ["diff-tree", "-p", "--no-renames", base_tree, target_tree],
        )
        return diff_proc.stdout.decode("utf-8", errors="replace")

    filtered = _list_filtered_working_tree_paths(git_dir, repo_root)
    with tempfile.TemporaryDirectory(prefix="better-agy-diff-") as tmpdir:
        tmp_root = Path(tmpdir)
        temp_idx = tmp_root / "index"
        temp_obj = tmp_root / "objects"
        temp_obj.mkdir(parents=True, exist_ok=True)

        env = _git_env(temp_idx)
        env["GIT_OBJECT_DIRECTORY"] = str(temp_obj)
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(git_dir / "objects")

        if filtered:
            nul_paths = b"\x00".join(p.encode("utf-8") for p in filtered) + b"\x00"
            subprocess.run(
                [
                    "git",
                    "--git-dir",
                    str(git_dir),
                    "--work-tree",
                    str(repo_root),
                    "update-index",
                    "--add",
                    "--replace",
                    "-z",
                    "--stdin",
                ],
                input=nul_paths,
                cwd=str(repo_root),
                env=env,
                capture_output=True,
                check=True,
                timeout=5.0,
            )

        wt_tree = (
            subprocess.run(
                ["git", "--git-dir", str(git_dir), "write-tree"],
                env=env,
                capture_output=True,
                check=True,
                timeout=5.0,
            )
            .stdout.decode("utf-8", errors="replace")
            .strip()
        )
        diff_proc = subprocess.run(
            [
                "git",
                "--git-dir",
                str(git_dir),
                "diff-tree",
                "-p",
                "--no-renames",
                base_tree,
                wt_tree,
            ],
            env=env,
            capture_output=True,
            check=True,
            timeout=5.0,
        )
        return diff_proc.stdout.decode("utf-8", errors="replace")


def _prune_empty_parents(path: Path, stop_root: Path) -> None:
    parent = path.parent
    while parent != stop_root and parent.is_relative_to(stop_root):
        if parent.is_symlink():
            break
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def restore_snapshot(
    repo_root: Path,
    data_dir: Path,
    snapshot_id: str,
    apply: bool = False,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Preview (--dry-run) or safely apply a snapshot restore with pre-restore backup."""
    entry, jsonl_path = find_snapshot(
        repo_root, data_dir, snapshot_id, session_id=session_id
    )
    target_id = str(entry["id"])
    target_tree = str(entry["tree_sha"])
    snap_session_id = str(entry.get("session_id") or session_id or jsonl_path.stem)
    paths = get_timeline_paths(data_dir, repo_root, snap_session_id)
    git_dir = paths["git_dir"]

    if not apply:
        current_files = set(_list_filtered_working_tree_paths(git_dir, repo_root))
        target_files = _ls_tree_paths(git_dir, target_tree)
        deleted = sorted(current_files - target_files)
        return {
            "applied": False,
            "target_id": target_id,
            "backup_id": None,
            "deleted": deleted,
            "restored_tree": target_tree,
        }

    lock_file = paths["lock_file"]
    if not acquire_lock(lock_file, stale_seconds=10.0, timeout_seconds=5.0):
        raise RuntimeError(f"Could not acquire timeline lock: {lock_file}")

    try:
        backup = capture_snapshot(
            repo_root,
            data_dir,
            session_id=snap_session_id,
            event="pre-restore-backup",
            force=True,
            pin_backup_ref=True,
            locked=True,
        )
        if backup is None:
            raise RuntimeError("Failed to capture pre-restore backup")
        backup_id = str(backup["id"])
        backup_tree = str(backup["tree_sha"])

        diff_proc = _run_git(
            git_dir,
            [
                "diff-tree",
                "--no-renames",
                "--name-only",
                "--diff-filter=A",
                "-r",
                "-z",
                target_tree,
                backup_tree,
            ],
        )
        added_paths = [
            chunk.decode("utf-8", errors="surrogateescape")
            for chunk in diff_proc.stdout.split(b"\x00")
            if chunk
        ]

        repo_root_resolved = repo_root.resolve()
        deleted: list[str] = []
        for rel_str in added_paths:
            rel = Path(rel_str)
            if (
                rel.is_absolute()
                or not rel.parts
                or ".." in rel.parts
                or ".git" in rel.parts
            ):
                continue
            if _has_symlink_component(repo_root_resolved, rel):
                continue
            candidate = repo_root_resolved / rel
            if candidate.is_symlink():
                continue
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved == repo_root_resolved or not resolved.is_relative_to(
                repo_root_resolved
            ):
                continue
            if candidate.is_file():
                candidate.unlink()
                deleted.append(rel.as_posix())
                _prune_empty_parents(candidate, repo_root_resolved)

        base_dir = _timeline_base_dir(data_dir, repo_root_resolved)
        base_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".restore-idx-", dir=base_dir) as tmpdir:
            temp_idx = Path(tmpdir) / "index"
            _run_git(git_dir, ["read-tree", target_tree], index_file=temp_idx)
            _run_git(
                git_dir,
                ["checkout-index", "-a", "-f"],
                work_tree=repo_root_resolved,
                index_file=temp_idx,
            )
            temp_idx.unlink(missing_ok=True)

        atomic_write_text(paths["head_file"], f"{target_id}\n")

        return {
            "applied": True,
            "target_id": target_id,
            "backup_id": backup_id,
            "deleted": sorted(deleted),
            "restored_tree": target_tree,
        }
    finally:
        release_lock(lock_file)


def prune_all(
    repo_root: Path,
    data_dir: Path,
    days: int = DEFAULT_RETENTION_DAYS,
    keep: int = DEFAULT_RETENTION_KEEP,
) -> dict[str, Any]:
    """Prune expired sessions and enforce retention across all sessions for repo_root."""
    return prune_snapshots(repo_root, data_dir, session_id=None, days=days, keep=keep)


def _build_parser() -> argparse.ArgumentParser:
    common_sub = argparse.ArgumentParser(add_help=False)
    common_sub.add_argument("--repo", default=argparse.SUPPRESS)
    common_sub.add_argument("--session", default=argparse.SUPPRESS)

    parser = argparse.ArgumentParser(
        description="Inspect, diff, restore, and prune isolated better-agy timeline snapshots."
    )
    parser.add_argument("--repo", default=None, help="Workspace or repository path.")
    parser.add_argument("--session", default=None, help="Restrict lookup to session ID.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    list_p = subparsers.add_parser("list", parents=[common_sub], help="List snapshots.")
    list_p.add_argument("--limit", type=int, default=20, help="Maximum entries to show.")
    list_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON.")

    show_p = subparsers.add_parser("show", parents=[common_sub], help="Show snapshot metadata.")
    show_p.add_argument("snapshot_id", help="Snapshot ID.")

    diff_p = subparsers.add_parser("diff", parents=[common_sub], help="Diff snapshot.")
    diff_p.add_argument("snapshot_id", help="Base snapshot ID.")
    diff_p.add_argument(
        "--target",
        default="working-tree",
        help="Comparison target ('working-tree' or another snapshot ID).",
    )

    restore_p = subparsers.add_parser(
        "restore", parents=[common_sub], help="Preview or apply safe restore."
    )
    restore_p.add_argument("snapshot_id", help="Target snapshot ID.")
    mode_group = restore_p.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview restore without modifying files (default).",
    )
    mode_group.add_argument(
        "--apply",
        action="store_true",
        help="Capture pre-restore backup and restore working tree.",
    )

    prune_p = subparsers.add_parser("prune", parents=[common_sub], help="Prune expired sessions.")
    prune_p.add_argument("--days", type=int, default=DEFAULT_RETENTION_DAYS)
    prune_p.add_argument("--keep", type=int, default=DEFAULT_RETENTION_KEEP)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for timeline list, show, diff, restore, and prune."""
    configure_utf8_stdio()
    parser = _build_parser()
    args = parser.parse_args(argv)

    repo_arg = args.repo if args.repo is not None else os.getcwd()
    repo_root = resolve_repo_root([repo_arg])
    if repo_root is None:
        sys.stderr.write(f"Error: invalid or forbidden repository path: {repo_arg}\n")
        return 1

    data_dir = get_data_dir()
    session_id = args.session

    try:
        if args.command == "list":
            items = list_snapshots(
                repo_root, data_dir, session_id=session_id, limit=args.limit
            )
            if args.as_json:
                sys.stdout.write(json.dumps(items, indent=2, ensure_ascii=False) + "\n")
            elif not items:
                sys.stdout.write("No snapshots found.\n")
            else:
                for item in items:
                    sys.stdout.write(
                        f"{item.get('id')}\t{item.get('timestamp')}\t"
                        f"{item.get('event')}\t{item.get('summary')}\n"
                    )
            return 0

        if args.command == "show":
            record = show_snapshot(
                repo_root, data_dir, args.snapshot_id, session_id=session_id
            )
            sys.stdout.write(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
            return 0

        if args.command == "diff":
            patch = diff_snapshot(
                repo_root,
                data_dir,
                args.snapshot_id,
                target=args.target,
                session_id=session_id,
            )
            sys.stdout.write(patch)
            if patch and not patch.endswith("\n"):
                sys.stdout.write("\n")
            return 0

        if args.command == "restore":
            result = restore_snapshot(
                repo_root,
                data_dir,
                args.snapshot_id,
                apply=bool(args.apply),
                session_id=session_id,
            )
            sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
            return 0

        if args.command == "prune":
            result = prune_all(repo_root, data_dir, days=args.days, keep=args.keep)
            sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
            return 0
    except (KeyError, ValueError, FileNotFoundError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
