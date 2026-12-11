from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from common import (  # noqa: E402
    acquire_lock,
    append_bounded_log,
    atomic_write_text,
    configure_utf8_stdio,
    get_data_dir,
    read_stdin_json,
    release_lock,
    repo_hash,
)

DEFAULT_MAX_FILE_BYTES = 5 * 1024 * 1024
DEFAULT_RETENTION_DAYS = 14
DEFAULT_RETENTION_KEEP = 50
# Hook captures above these caps cannot hash every blob inside the 5 s git timeout when cold.
MAX_SNAPSHOT_FILES = 5000
MAX_SNAPSHOT_BYTES = 50 * 1024 * 1024
_TOO_LARGE_RECHECK_SECONDS = 600.0
_SNAP_REF_PREFIX = "refs/better-agy/snaps/"
_EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

_SHELL_METACHARS = ("&", ">", "<", "|", ";", "`", "$(", "(", ")", "\n", "\r")
_SIMPLE_READONLY_CMDS = frozenset(
    {"ls", "dir", "cat", "findstr", "pwd", "echo", "which", "where"}
)
_GIT_READONLY_SUBCMDS = frozenset({"status", "diff", "log", "show", "branch"})
_GIT_BRANCH_READONLY_FLAGS = frozenset(
    {"--list", "-a", "--all", "-r", "--remotes", "-v", "-vv", "--show-current"}
)
_READONLY_MCP_TOOLS = frozenset({"batch_search", "quick_outline", "read_slices"})
_GIT_ENV_STRIP = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)


class WorkspaceTooLarge(Exception):
    """Raised when a workspace exceeds the hook snapshot caps."""


def is_readonly_command(command: str) -> bool:
    """Conservatively return True only for known side-effect-free commands."""
    if not isinstance(command, str) or not command.strip():
        return False
    for token in _SHELL_METACHARS:
        if token in command:
            return False

    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not tokens:
        return False

    cmd_name = Path(tokens[0]).name.lower()
    if cmd_name.endswith(".exe"):
        cmd_name = cmd_name[:-4]

    args = tokens[1:]

    if cmd_name == "git":
        idx = 0
        while idx < len(args) and args[idx] == "--no-pager":
            idx += 1
        if idx >= len(args):
            return False

        subcmd = args[idx]
        if subcmd.startswith("-") or subcmd not in _GIT_READONLY_SUBCMDS:
            return False

        rest = args[idx + 1 :]
        for arg in rest:
            if (
                arg == "-c"
                or arg.startswith("-c=")
                or arg == "--output"
                or arg.startswith("--output=")
                or arg == "--ext-diff"
                or arg == "--textconv"
                or arg == "--exec-path"
                or arg.startswith("--exec-path=")
            ):
                return False

        if subcmd == "branch":
            return all(arg in _GIT_BRANCH_READONLY_FLAGS for arg in rest)
        return True

    if cmd_name == "rg":
        for arg in args:
            if arg == "--pre" or arg.startswith("--pre=") or arg.startswith("--pre-glob"):
                return False
        return True

    return cmd_name in _SIMPLE_READONLY_CMDS


def _is_secret_name(name: str) -> bool:
    lower = name.lower()
    return lower.startswith(".env") or lower.endswith(".pem") or lower.endswith(".key")


def _has_symlink_component(repo_root: Path, rel_path: Path) -> bool:
    curr = repo_root
    for part in rel_path.parts:
        curr = curr / part
        if curr.is_symlink():
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(curr):
            return True
    return False


def filter_snapshot_paths(
    paths: list[str],
    repo_root: Path,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int | None = None,
) -> list[str]:
    """Filter candidate paths to regular, non-secret, in-repo files <= max_file_bytes; raise WorkspaceTooLarge past max_total_bytes."""
    try:
        repo_root_resolved = repo_root.resolve()
    except OSError:
        return []

    kept: list[str] = []
    seen: set[str] = set()
    safe_dirs: dict[Path, bool] = {}
    total_bytes = 0

    for raw in paths:
        if not isinstance(raw, str) or not raw:
            continue
        rel = Path(raw)
        if rel.is_absolute() or not rel.parts:
            continue
        if ".." in rel.parts or rel.parts[0] == ".git" or ".git" in rel.parts:
            continue
        if _is_secret_name(rel.name):
            continue

        posix_rel = rel.as_posix()
        if posix_rel in seen:
            continue

        try:
            parent = rel.parent
            if parent not in safe_dirs:
                # Links hide only in directories (lstat rejects a linked file), so check each once.
                safe_dirs[parent] = not _has_symlink_component(repo_root, parent) and (
                    (repo_root / parent).resolve().is_relative_to(repo_root_resolved)
                )
            if not safe_dirs[parent]:
                continue
            candidate = repo_root / rel
            st = os.lstat(candidate)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size > max_file_bytes:
                continue
        except OSError:
            continue

        seen.add(posix_rel)
        kept.append(posix_rel)
        total_bytes += st.st_size
        if max_total_bytes is not None and total_bytes > max_total_bytes:
            raise WorkspaceTooLarge(f"more than {max_total_bytes // (1024 * 1024)} MB")

    return kept


def _parse_timestamp(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def compute_retention_plan(
    entries: list[dict[str, Any]],
    now_ts: float,
    days: int = DEFAULT_RETENTION_DAYS,
    keep: int = DEFAULT_RETENTION_KEEP,
) -> tuple[list[dict[str, Any]], bool]:
    """Return (kept_entries, session_expired) pinning #0 and keeping newest keep - 1."""
    if not entries:
        return ([], True)

    cutoff = now_ts - max(0, days) * 86400.0
    timestamps = [
        ts
        for entry in entries
        if (ts := _parse_timestamp(entry.get("timestamp"))) is not None
    ]
    if timestamps and max(timestamps) < cutoff:
        return ([], True)

    if keep <= 0:
        return ([], False)

    pinned: dict[str, Any] | None = None
    for entry in entries:
        if entry.get("seq") == 0:
            pinned = entry
            break

    if pinned is None:
        return (list(entries[-keep:]), False)

    rest = [entry for entry in entries if entry is not pinned]
    if keep == 1:
        return ([pinned], False)

    tail = rest[-(keep - 1) :]
    return ([pinned, *tail], False)


def _is_forbidden_root(path: Path) -> bool:
    try:
        resolved = path.resolve()
        home_resolved = Path.home().resolve()
    except OSError:
        return True
    if resolved == resolved.parent:
        return True
    if resolved == home_resolved:
        return True
    return False


def resolve_repo_root(workspace_paths: list[str] | None) -> Path | None:
    """Resolve workspacePaths[0] to git toplevel or workspace dir, rejecting root and home."""
    if not isinstance(workspace_paths, list) or not workspace_paths:
        return None
    first = workspace_paths[0]
    if not isinstance(first, str) or not first.strip():
        return None

    try:
        resolved = Path(first.strip()).expanduser().resolve()
    except OSError:
        return None

    if not resolved.exists():
        return None
    if resolved.is_file():
        resolved = resolved.parent
    if not resolved.is_dir() or _is_forbidden_root(resolved):
        return None

    target = resolved
    try:
        proc = subprocess.run(
            ["git", "-C", str(resolved), "rev-parse", "--show-toplevel"],
            env=_git_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            toplevel = Path(proc.stdout.strip()).resolve()
            if toplevel.is_dir():
                target = toplevel
    except (OSError, subprocess.SubprocessError):
        pass

    if _is_forbidden_root(target):
        return None
    return target


def _safe_session_id(session_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", session_id.strip())
    return cleaned or "default"


def get_timeline_paths(data_dir: Path, repo_root: Path, session_id: str) -> dict[str, Path]:
    """Return canonical paths for an isolated repository timeline and session."""
    base_dir = data_dir / "timeline" / repo_hash(repo_root)
    sessions_dir = base_dir / "sessions"
    safe_sid = _safe_session_id(session_id)
    return {
        "base_dir": base_dir,
        "git_dir": base_dir / "repo.git",
        "index_file": base_dir / "index",
        "sessions_dir": sessions_dir,
        "jsonl_file": sessions_dir / f"{safe_sid}.jsonl",
        "head_file": base_dir / "heads" / safe_sid,
        "lock_file": base_dir / "timeline.lock",
        "too_large_file": base_dir / "too_large",
    }


def _git_env(index_file: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    for key in _GIT_ENV_STRIP:
        env.pop(key, None)
    env["GIT_AUTHOR_NAME"] = "better-agy"
    env["GIT_AUTHOR_EMAIL"] = "better-agy@local"
    env["GIT_COMMITTER_NAME"] = "better-agy"
    env["GIT_COMMITTER_EMAIL"] = "better-agy@local"
    if index_file is not None:
        env["GIT_INDEX_FILE"] = str(index_file)
    return env


def _run_git(
    git_dir: Path,
    args: list[str],
    *,
    work_tree: Path | None = None,
    index_file: Path | None = None,
    input_bytes: bytes | None = None,
    cwd: Path | None = None,
    check: bool = True,
    timeout: float | None = 5.0,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    # core.longpaths: Git for Windows fails on paths over 260 chars without it; other gits ignore it.
    cmd = ["git", "-c", "core.longpaths=true", "--git-dir", str(git_dir)]
    if work_tree is not None:
        cmd.extend(["--work-tree", str(work_tree)])
    cmd.extend(args)
    env = _git_env(index_file)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        cmd,
        input=input_bytes,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        capture_output=True,
        check=check,
        timeout=timeout,
    )


def _list_snapshot_paths(
    git_dir: Path,
    repo_root: Path,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    capped: bool = False,
) -> list[str]:
    """List untracked-style working-tree files passing snapshot safety filters, without touching repo.git."""
    with tempfile.TemporaryDirectory(prefix="better-agy-ls-") as tmpdir:
        ls_proc = _run_git(
            git_dir,
            ["ls-files", "--others", "--exclude-standard", "-z"],
            work_tree=repo_root,
            index_file=Path(tmpdir) / "empty-index",
            cwd=repo_root,
        )
    raw_paths = [
        chunk.decode("utf-8", errors="surrogateescape")
        for chunk in ls_proc.stdout.split(b"\x00")
        if chunk
    ]
    if capped and len(raw_paths) > MAX_SNAPSHOT_FILES:
        raise WorkspaceTooLarge(f"{len(raw_paths)} files > {MAX_SNAPSHOT_FILES}")
    return filter_snapshot_paths(
        raw_paths,
        repo_root,
        max_file_bytes=max_file_bytes,
        max_total_bytes=MAX_SNAPSHOT_BYTES if capped else None,
    )


def _list_capped_snapshot_paths(
    paths: dict[str, Path],
    repo_root: Path,
    data_dir: Path,
    event: str,
    max_file_bytes: int,
) -> list[str] | None:
    """List snapshot paths for a hook capture, or None while the workspace exceeds the caps (logged once)."""
    marker = paths["too_large_file"]
    try:
        if time.time() - marker.stat().st_mtime < _TOO_LARGE_RECHECK_SECONDS:
            return None
    except OSError:
        pass
    try:
        filtered = _list_snapshot_paths(
            paths["git_dir"], repo_root, max_file_bytes=max_file_bytes, capped=True
        )
    except WorkspaceTooLarge as exc:
        if not marker.exists():
            stamp = datetime.now(timezone.utc).isoformat()
            append_bounded_log(
                data_dir / "timeline.log", f"{stamp} {event} skipped {repo_root}: {exc}"
            )
        atomic_write_text(marker, f"{exc}\n")
        return None
    marker.unlink(missing_ok=True)
    return filtered


@contextmanager
def _timeline_lock(
    lock_file: Path, locked: bool, timeout_seconds: float
) -> Iterator[bool]:
    if locked:
        yield True
        return
    acquired = acquire_lock(lock_file, stale_seconds=10.0, timeout_seconds=timeout_seconds)
    try:
        yield acquired
    finally:
        if acquired:
            release_lock(lock_file)


def _nul_join(paths: list[str]) -> bytes:
    return b"\x00".join(p.encode("utf-8", errors="surrogateescape") for p in paths) + b"\x00"


def _ensure_bare_repo(git_dir: Path) -> None:
    if (git_dir / "HEAD").is_file():
        return
    git_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--bare", str(git_dir)],
        env=_git_env(),
        capture_output=True,
        check=True,
        timeout=5.0,
    )
    subprocess.run(
        ["git", "--git-dir", str(git_dir), "config", "core.autocrlf", "false"],
        env=_git_env(),
        capture_output=True,
        check=True,
        timeout=5.0,
    )


def _read_jsonl_entries(jsonl_file: Path) -> list[dict[str, Any]]:
    if not jsonl_file.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        text = jsonl_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            item = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(item, dict):
            entries.append(item)
    return entries


def _write_jsonl_entries(jsonl_file: Path, entries: list[dict[str, Any]]) -> None:
    content = "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries)
    atomic_write_text(jsonl_file, content)


def _find_entry_by_id(
    snapshot_id: str,
    current_entries: list[dict[str, Any]],
    sessions_dir: Path,
) -> dict[str, Any] | None:
    for entry in current_entries:
        if entry.get("id") == snapshot_id:
            return entry
    if not sessions_dir.is_dir():
        return None
    for jsonl_path in sessions_dir.glob("*.jsonl"):
        for entry in _read_jsonl_entries(jsonl_path):
            if entry.get("id") == snapshot_id:
                return entry
    return None


def _prune_snapshots_unlocked(
    repo_root: Path,
    data_dir: Path,
    session_id: str | None = None,
    days: int = DEFAULT_RETENTION_DAYS,
    keep: int = DEFAULT_RETENTION_KEEP,
) -> dict[str, Any]:
    paths = get_timeline_paths(data_dir, repo_root, session_id or "default")
    sessions_dir = paths["sessions_dir"]
    git_dir = paths["git_dir"]

    if not sessions_dir.is_dir():
        return {"pruned_entries": 0, "expired_sessions": 0, "kept_sessions": 0}

    targets = (
        [paths["jsonl_file"]]
        if session_id is not None
        else sorted(sessions_dir.glob("*.jsonl"))
    )

    now_ts = time.time()
    refs_ok = True
    pruned_entries = 0
    expired_sessions = 0
    kept_sessions = 0

    for jsonl_path in targets:
        if not jsonl_path.is_file():
            continue
        entries = _read_jsonl_entries(jsonl_path)
        kept, expired = compute_retention_plan(entries, now_ts, days=days, keep=keep)
        repo_exists = (git_dir / "HEAD").is_file()
        kept_ids = {e.get("id") for e in kept}
        ref_ops = [
            f"update {_SNAP_REF_PREFIX}{e['id']} {e['commit_sha']}\n"
            for e in kept
            if e.get("id") and e.get("commit_sha")
        ] + [
            f"delete {_SNAP_REF_PREFIX}{e['id']}\n"
            for e in entries
            if e.get("id") and e.get("id") not in kept_ids
        ]
        if repo_exists and ref_ops:
            ref_proc = _run_git(
                git_dir,
                ["update-ref", "--stdin"],
                input_bytes="".join(ref_ops).encode("utf-8"),
                check=False,
            )
            if ref_proc.returncode != 0:
                refs_ok = False

        if expired:
            ref_name = f"refs/better-agy/sessions/{jsonl_path.stem}"
            if repo_exists:
                _run_git(git_dir, ["update-ref", "-d", ref_name], check=False)
            try:
                jsonl_path.unlink(missing_ok=True)
            except OSError:
                pass
            expired_sessions += 1
            pruned_entries += len(entries)
        else:
            kept_sessions += 1
            if len(kept) != len(entries):
                _write_jsonl_entries(jsonl_path, kept)
                pruned_entries += len(entries) - len(kept)

    # Skip gc when ref sync failed: legacy snapshots may be pinned only by snap refs.
    if pruned_entries > 0 and refs_ok and (git_dir / "HEAD").is_file():
        _run_git(git_dir, ["gc", "--auto", "--quiet"], check=False, timeout=None)

    return {
        "pruned_entries": pruned_entries,
        "expired_sessions": expired_sessions,
        "kept_sessions": kept_sessions,
    }


def prune_snapshots(
    repo_root: Path,
    data_dir: Path,
    session_id: str | None = None,
    days: int = DEFAULT_RETENTION_DAYS,
    keep: int = DEFAULT_RETENTION_KEEP,
    locked: bool = False,
) -> dict[str, Any]:
    """Apply 50/14d retention across one or all sessions, exempting backup refs."""
    paths = get_timeline_paths(data_dir, repo_root, session_id or "default")
    with _timeline_lock(paths["lock_file"], locked, 5.0) as ok:
        if not ok:
            return {"pruned_entries": 0, "expired_sessions": 0, "kept_sessions": 0}
        return _prune_snapshots_unlocked(
            repo_root, data_dir, session_id=session_id, days=days, keep=keep
        )


def _capture_snapshot_unlocked(
    repo_root: Path,
    data_dir: Path,
    session_id: str,
    event: str,
    tool_name: str = "",
    summary: str = "",
    parent_id: str | None = None,
    force: bool = False,
    pin_backup_ref: bool = False,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> dict[str, Any] | None:
    paths = get_timeline_paths(data_dir, repo_root, session_id)
    git_dir = paths["git_dir"]
    index_file = paths["index_file"]
    jsonl_file = paths["jsonl_file"]
    head_file = paths["head_file"]
    sessions_dir = paths["sessions_dir"]

    paths["base_dir"].mkdir(parents=True, exist_ok=True)
    sessions_dir.mkdir(parents=True, exist_ok=True)
    _ensure_bare_repo(git_dir)

    existing = _read_jsonl_entries(jsonl_file)
    if event == "PreToolUse" and not force and existing:
        return None

    # Hook captures must fit the hook timeout; forced ones (pre-restore backup) must never be skipped.
    if force:
        filtered = _list_snapshot_paths(git_dir, repo_root, max_file_bytes=max_file_bytes)
    else:
        filtered = _list_capped_snapshot_paths(paths, repo_root, data_dir, event, max_file_bytes)
        if filtered is None:
            return None

    # A git killed by our timeout leaves index.lock behind; we hold the timeline lock, so it is stale.
    Path(f"{index_file}.lock").unlink(missing_ok=True)
    # Persistent index: git reuses cached stat info, so unchanged files are not rehashed.
    cached_proc = _run_git(
        git_dir,
        ["ls-files", "--cached", "-z"],
        work_tree=repo_root,
        index_file=index_file,
        cwd=repo_root,
    )
    index_paths = {
        chunk.decode("utf-8", errors="surrogateescape")
        for chunk in cached_proc.stdout.split(b"\x00")
        if chunk
    }
    stale = sorted(index_paths - set(filtered))
    if stale:
        _run_git(
            git_dir,
            ["update-index", "--force-remove", "-z", "--stdin"],
            work_tree=repo_root,
            index_file=index_file,
            input_bytes=_nul_join(stale),
            cwd=repo_root,
        )

    if filtered:
        _run_git(
            git_dir,
            ["update-index", "--add", "--remove", "--replace", "-z", "--stdin"],
            work_tree=repo_root,
            index_file=index_file,
            input_bytes=_nul_join(filtered),
            cwd=repo_root,
        )

    tree_sha = _run_git(
        git_dir, ["write-tree"], index_file=index_file
    ).stdout.decode("utf-8", errors="replace").strip()

    seq = max((int(entry.get("seq", -1)) for entry in existing), default=-1) + 1
    snap_prefix = _safe_session_id(session_id)[:8]
    snap_id = f"{snap_prefix}-{seq:04d}"

    resolved_parent_id = parent_id
    if resolved_parent_id is None and seq > 0:
        if head_file.is_file():
            try:
                head_text = head_file.read_text(encoding="utf-8").strip()
                resolved_parent_id = head_text or None
            except OSError:
                resolved_parent_id = None
        if resolved_parent_id is None and existing:
            resolved_parent_id = existing[-1].get("id")

    parent_entry = (
        _find_entry_by_id(resolved_parent_id, existing, sessions_dir)
        if resolved_parent_id is not None
        else None
    )

    if not force and seq > 0 and parent_entry is not None:
        if parent_entry.get("tree_sha") == tree_sha:
            return None

    # No -p: parent_id is logical history only, so pruned commits stay unreachable and gc-able.
    commit_sha = (
        _run_git(git_dir, ["commit-tree", tree_sha, "-m", f"{event}: {snap_id}"])
        .stdout.decode("utf-8", errors="replace")
        .strip()
    )

    session_ref = f"refs/better-agy/sessions/{_safe_session_id(session_id)}"
    _run_git(git_dir, ["update-ref", session_ref, commit_sha])
    _run_git(git_dir, ["update-ref", f"{_SNAP_REF_PREFIX}{snap_id}", commit_sha])
    if pin_backup_ref:
        _run_git(git_dir, ["update-ref", f"refs/better-agy/backups/{snap_id}", commit_sha])

    if parent_entry is not None and parent_entry.get("tree_sha"):
        diff_proc = _run_git(
            git_dir,
            [
                "diff-tree",
                "--no-renames",
                "--name-only",
                "-r",
                "-z",
                str(parent_entry["tree_sha"]),
                tree_sha,
            ],
        )
        changed_files = sorted(
            chunk.decode("utf-8", errors="replace")
            for chunk in diff_proc.stdout.split(b"\x00")
            if chunk
        )
    else:
        changed_files = sorted(filtered)

    record: dict[str, Any] = {
        "schema_version": 1,
        "id": snap_id,
        "seq": seq,
        "parent_id": resolved_parent_id,
        "tree_sha": tree_sha,
        "commit_sha": commit_sha,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "event": event,
        "tool_name": tool_name,
        "summary": summary,
        "changed_files": changed_files,
    }

    existing.append(record)
    _write_jsonl_entries(jsonl_file, existing)
    atomic_write_text(head_file, f"{snap_id}\n")

    _prune_snapshots_unlocked(repo_root, data_dir, session_id=session_id)
    return record


def capture_snapshot(
    repo_root: Path,
    data_dir: Path,
    session_id: str,
    event: str,
    tool_name: str = "",
    summary: str = "",
    parent_id: str | None = None,
    force: bool = False,
    pin_backup_ref: bool = False,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    locked: bool = False,
    lock_timeout: float = 5.0,
) -> dict[str, Any] | None:
    """Capture an isolated git snapshot in PLUGIN_DATA without touching project .git."""
    paths = get_timeline_paths(data_dir, repo_root, session_id)
    with _timeline_lock(paths["lock_file"], locked, lock_timeout) as ok:
        if not ok:
            return None
        return _capture_snapshot_unlocked(
            repo_root,
            data_dir,
            session_id,
            event,
            tool_name=tool_name,
            summary=summary,
            parent_id=parent_id,
            force=force,
            pin_backup_ref=pin_backup_ref,
            max_file_bytes=max_file_bytes,
        )


def _commands_are_readonly(commands: Any) -> bool:
    if not isinstance(commands, list) or not commands:
        return False
    for item in commands:
        if isinstance(item, dict):
            cmd = item.get("command")
        elif isinstance(item, str):
            cmd = item
        else:
            return False
        if not isinstance(cmd, str) or not is_readonly_command(cmd):
            return False
    return True


def _is_readonly_tool_call(tool_name: str, tool_args: dict[str, Any]) -> bool:
    if tool_name == "run_command":
        cmd = tool_args.get("CommandLine") or tool_args.get("command") or ""
        return isinstance(cmd, str) and is_readonly_command(cmd)

    if tool_name == "run_checks":
        return _commands_are_readonly(tool_args.get("commands"))

    if tool_name == "call_mcp_tool":
        mcp_tool = str(tool_args.get("ToolName") or "")
        if mcp_tool == "apply_edits":
            return False
        mcp_args = tool_args.get("Arguments")
        if isinstance(mcp_args, str):
            try:
                mcp_args = json.loads(mcp_args)
            except ValueError:
                mcp_args = {}
        if not isinstance(mcp_args, dict):
            mcp_args = {}
        if mcp_tool == "run_checks":
            return _commands_are_readonly(mcp_args.get("commands"))
        return mcp_tool in _READONLY_MCP_TOOLS

    return False


def _build_summary(event: str, tool_name: str, tool_args: dict[str, Any]) -> str:
    if tool_name == "run_command":
        cmd = str(tool_args.get("CommandLine") or tool_args.get("command") or "").strip()
        if cmd:
            return cmd[:120]
    for key in ("TargetFile", "AbsolutePath", "path", "ToolName"):
        val = tool_args.get(key)
        if isinstance(val, str) and val.strip():
            return f"{tool_name}: {val.strip()}"[:120]
    return tool_name or event


def handle_hook_event(
    payload: dict[str, Any],
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Process PreToolUse, PostToolUse, or Stop hook payload fail-open."""
    hook_event = str(payload.get("hookEventName") or "")
    default_response: dict[str, Any] = (
        {"decision": "allow"} if hook_event == "PreToolUse" else {}
    )

    try:
        if hook_event not in {"PreToolUse", "PostToolUse", "Stop"}:
            return default_response

        session_id = str(payload.get("conversationId") or "").strip()
        if not session_id:
            return default_response

        workspace_paths = payload.get("workspacePaths")
        repo_root = resolve_repo_root(
            workspace_paths if isinstance(workspace_paths, list) else None
        )
        if repo_root is None:
            return default_response

        resolved_data_dir = data_dir if data_dir is not None else get_data_dir()

        if hook_event in {"PreToolUse", "PostToolUse"}:
            tool_call = payload.get("toolCall")
            if not isinstance(tool_call, dict):
                tool_call = {}
            tool_name = str(tool_call.get("name") or "")
            tool_args = tool_call.get("args")
            if not isinstance(tool_args, dict):
                tool_args = {}

            if _is_readonly_tool_call(tool_name, tool_args):
                return default_response

            if hook_event == "PreToolUse":
                paths = get_timeline_paths(resolved_data_dir, repo_root, session_id)
                if paths["jsonl_file"].is_file() and paths["jsonl_file"].stat().st_size > 0:
                    return default_response

            summary = _build_summary(hook_event, tool_name, tool_args)
            capture_snapshot(
                repo_root,
                resolved_data_dir,
                session_id=session_id,
                event=hook_event,
                tool_name=tool_name,
                summary=summary,
                lock_timeout=1.0,
            )
            return default_response

        capture_snapshot(
            repo_root,
            resolved_data_dir,
            session_id=session_id,
            event="Stop",
            tool_name="",
            summary="Stop",
            lock_timeout=1.0,
        )
        return default_response
    except Exception as exc:
        try:
            log_path = (data_dir if data_dir is not None else get_data_dir()) / "timeline.log"
            stamp = datetime.now(timezone.utc).isoformat()
            msg = f"{type(exc).__name__}: {exc}"[:300]
            append_bounded_log(log_path, f"{stamp} {hook_event} {msg}")
        except Exception:
            pass
        return default_response


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Antigravity PreToolUse, PostToolUse, and Stop hooks."""
    del argv
    configure_utf8_stdio()
    payload = read_stdin_json()
    result = handle_hook_event(payload)
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
