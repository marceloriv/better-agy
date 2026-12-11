from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import timeline_cli
import timeline_hook


def _ls_tree_names(git_dir: Path, tree_sha: str) -> set[str]:
    proc = subprocess.run(
        ["git", "--git-dir", str(git_dir), "ls-tree", "-r", "--name-only", "-z", tree_sha],
        check=True,
        capture_output=True,
    )
    return {
        chunk.decode("utf-8", errors="replace")
        for chunk in proc.stdout.split(b"\x00")
        if chunk
    }


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_timeline_readonly_command_classifier():
    allowed = [
        "git status",
        "git diff HEAD",
        "git log -n 5",
        "git show HEAD:README.md",
        "git branch --show-current",
        "git branch --list",
        "git branch -vv",
        "ls -la",
        "dir",
        "cat a.txt",
        "rg foo src",
        "findstr foo a.txt",
        "pwd",
        "echo ok",
        "which git",
        "where python",
    ]
    for cmd in allowed:
        assert timeline_hook.is_readonly_command(cmd) is True, f"Expected readonly: {cmd}"

    rejected = [
        "",
        "   ",
        "echo 'unclosed",
        "echo hi>a.txt",
        "echo hi>>a.txt",
        "cat <a.txt",
        "git status&&rm x",
        "git status & calc",
        "ls | wc -l",
        "git status; rm -rf /",
        "echo `id`",
        "echo $(id)",
        "echo (hi)",
        "git status\nrm -rf /",
        "git status\rrm -rf /",
        "git -c core.pager=cat status",
        "git diff --output=x",
        "git diff --output x",
        "git diff --ext-diff",
        "git diff --textconv",
        "git branch tmp",
        "git branch -d tmp",
        "rg --pre=sh foo",
        "rg --pre sh foo",
        "python build.py",
    ]
    for cmd in rejected:
        assert timeline_hook.is_readonly_command(cmd) is False, f"Expected mutating/rejected: {cmd}"


def test_timeline_pretooluse_captures_baseline_zero_and_allows(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "workspace"
    repo.mkdir()
    (repo / "app.py").write_text("print('v1')\n", encoding="utf-8")

    # Read-only PreToolUse calls must skip snapshot #0 and allow.
    for tool_call in [
        {"name": "run_command", "args": {"CommandLine": "git status"}},
        {"name": "run_checks", "args": {"commands": [{"command": "ls"}]}},
        {
            "name": "call_mcp_tool",
            "args": {"ToolName": "run_checks", "Arguments": {"commands": [{"command": "pwd"}]}},
        },
    ]:
        res = timeline_hook.handle_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "sess-readonly-001",
                "workspacePaths": [str(repo)],
                "toolCall": tool_call,
            },
            data_dir=isolated_data_dir,
        )
        assert res == {"decision": "allow"}
        paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-readonly-001")
        assert not paths["jsonl_file"].exists()

    # Mutating PreToolUse (edit_file) captures baseline #0 and returns allow.
    res = timeline_hook.handle_hook_event(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "sess-edit-123456",
            "workspacePaths": [str(repo)],
            "toolCall": {"name": "edit_file", "args": {"TargetFile": str(repo / "app.py")}},
        },
        data_dir=isolated_data_dir,
    )
    assert res == {"decision": "allow"}
    assert not (repo / ".git").exists()

    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-edit-123456")
    assert paths["git_dir"].is_dir()
    assert not (paths["git_dir"] / "objects" / "info" / "alternates").exists()
    entries = _read_jsonl(paths["jsonl_file"])
    assert len(entries) == 1
    assert entries[0]["schema_version"] == 1
    assert entries[0]["seq"] == 0
    assert entries[0]["parent_id"] is None
    assert entries[0]["id"] == "sess-edi-0000"
    assert "app.py" in _ls_tree_names(paths["git_dir"], entries[0]["tree_sha"])

    # call_mcp_tool apply_edits is treated as mutating.
    res_mcp = timeline_hook.handle_hook_event(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "sess-mcp-123456",
            "workspacePaths": [str(repo)],
            "toolCall": {"name": "call_mcp_tool", "args": {"ToolName": "apply_edits"}},
        },
        data_dir=isolated_data_dir,
    )
    assert res_mcp == {"decision": "allow"}
    mcp_paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-mcp-123456")
    assert len(_read_jsonl(mcp_paths["jsonl_file"])) == 1

    # Fail-open on internal exception.
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(timeline_hook, "capture_snapshot", _boom)
    assert (
        timeline_hook.handle_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "sess-fail-open",
                "workspacePaths": [str(repo)],
                "toolCall": {"name": "write_file", "args": {}},
            },
            data_dir=isolated_data_dir,
        )
        == {"decision": "allow"}
    )
    assert (
        timeline_hook.handle_hook_event(
            {
                "hookEventName": "PostToolUse",
                "conversationId": "sess-fail-open",
                "workspacePaths": [str(repo)],
                "toolCall": {"name": "write_file", "args": {}},
            },
            data_dir=isolated_data_dir,
        )
        == {}
    )


def test_timeline_captures_file_deletions_and_ignores_external_symlinks(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "nongit_proj"
    repo.mkdir()
    (repo / ".gitignore").write_text("ignored.txt\nbuild/\n", encoding="utf-8")
    (repo / "a.txt").write_text("alpha\n", encoding="utf-8")
    (repo / "b.txt").write_text("beta\n", encoding="utf-8")
    (repo / "ignored.txt").write_text("skip\n", encoding="utf-8")
    (repo / "build").mkdir()
    (repo / "build" / "out.bin").write_bytes(b"\x00\x01")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / ".env.local").write_text("SECRET=2\n", encoding="utf-8")
    (repo / "cert.pem").write_text("pem\n", encoding="utf-8")
    (repo / "secret.key").write_text("key\n", encoding="utf-8")
    (repo / "big.bin").write_bytes(b"x" * (5 * 1024 * 1024 + 64))

    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    symlink_created = False
    try:
        os.symlink(outside, repo / "ext_link.txt")
        symlink_created = True
    except OSError:
        pass

    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-del-01",
        event="PreToolUse",
        tool_name="edit_file",
    )
    assert snap0 is not None
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-del-01")
    tree0 = _ls_tree_names(paths["git_dir"], snap0["tree_sha"])
    assert {".gitignore", "a.txt", "b.txt"}.issubset(tree0)
    for excluded in (
        "ignored.txt",
        "build/out.bin",
        ".env",
        ".env.local",
        "cert.pem",
        "secret.key",
        "big.bin",
        "ext_link.txt",
    ):
        assert excluded not in tree0

    # Delete b.txt and edit a.txt -> snapshot #1 must drop b.txt from tree.
    (repo / "b.txt").unlink()
    (repo / "a.txt").write_text("alpha v2\n", encoding="utf-8")
    snap1 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-del-01",
        event="PostToolUse",
        tool_name="edit_file",
    )
    assert snap1 is not None
    assert snap1["seq"] == 1
    assert snap1["parent_id"] == snap0["id"]
    assert "b.txt" in snap1["changed_files"]
    assert "a.txt" in snap1["changed_files"]
    tree1 = _ls_tree_names(paths["git_dir"], snap1["tree_sha"])
    assert "a.txt" in tree1
    assert "b.txt" not in tree1
    blob = subprocess.run(
        ["git", "--git-dir", str(paths["git_dir"]), "show", f"{snap1['tree_sha']}:a.txt"],
        check=True,
        capture_output=True,
    ).stdout
    assert blob.replace(b"\r\n", b"\n") == b"alpha v2\n"

    # Always verify external symlink / traversal rejection in filter_snapshot_paths even if OS blocks os.symlink.
    if not symlink_created:
        # Links hide in directory components: a linked file itself fails the lstat S_ISREG check.
        orig_is_symlink = Path.is_symlink
        orig_resolve = Path.resolve

        def fake_is_symlink(self: Path) -> bool:
            if self.name == "sim_link_dir":
                return True
            return orig_is_symlink(self)

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "sim_escape_dir":
                return tmp_path.resolve()
            return orig_resolve(self, strict=strict)

        for dir_name in ("sim_link_dir", "sim_escape_dir"):
            (repo / dir_name).mkdir()
            (repo / dir_name / "f.txt").write_text("x\n", encoding="utf-8")
        monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
        monkeypatch.setattr(Path, "resolve", fake_resolve)
        filtered = timeline_hook.filter_snapshot_paths(
            [
                "a.txt",
                "sim_link_dir/f.txt",
                "sim_escape_dir/f.txt",
                "../outside.txt",
                ".git/config",
            ],
            repo,
        )
        assert filtered == ["a.txt"]
    else:
        filtered = timeline_hook.filter_snapshot_paths(
            ["a.txt", "ext_link.txt", "../outside.txt", ".git/config"],
            repo,
        )
        assert filtered == ["a.txt"]


def test_timeline_retention_pins_snapshot_zero_at_50_max(
    tmp_path: Path,
    isolated_data_dir: Path,
):
    repo = tmp_path / "proj"
    repo.mkdir()
    target = repo / "counter.txt"

    session_id = "sess-ret-999"
    for i in range(53):
        target.write_text(f"state-{i}\n", encoding="utf-8")
        snap = timeline_hook.capture_snapshot(
            repo,
            isolated_data_dir,
            session_id=session_id,
            event="PreToolUse" if i == 0 else "PostToolUse",
            tool_name="edit_file",
        )
        assert snap is not None
        assert snap["seq"] == i

    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, session_id)
    entries = _read_jsonl(paths["jsonl_file"])
    assert len(entries) == 50
    seqs = [e["seq"] for e in entries]
    assert seqs[0] == 0
    assert seqs[1:] == list(range(4, 53))
    assert entries[0]["parent_id"] is None
    for prev, curr in zip(entries[1:], entries[2:]):
        assert curr["parent_id"] == prev["id"]
    assert entries[1]["parent_id"] == "sess-ret-0003"

    # Pure planner marks 15-day-old session as expired.
    old_ts = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    kept, expired = timeline_hook.compute_retention_plan(
        [{"seq": 0, "id": "s-0000", "timestamp": old_ts}],
        now_ts=datetime.now(timezone.utc).timestamp(),
        days=14,
        keep=50,
    )
    assert expired is True
    assert kept == []


def test_timeline_rejects_home_and_root_workspaces(
    tmp_path: Path,
    isolated_data_dir: Path,
):
    assert timeline_hook.resolve_repo_root(None) is None
    assert timeline_hook.resolve_repo_root([]) is None
    assert timeline_hook.resolve_repo_root([str(Path.home())]) is None
    assert timeline_hook.resolve_repo_root([str(Path(tmp_path.anchor))]) is None

    res = timeline_hook.handle_hook_event(
        {
            "hookEventName": "PostToolUse",
            "conversationId": "sess-home",
            "workspacePaths": [str(Path.home())],
            "toolCall": {"name": "write_file", "args": {}},
        },
        data_dir=isolated_data_dir,
    )
    assert res == {}
    assert not (isolated_data_dir / "timeline").exists()

    # Subdir inside a real git repo resolves to git toplevel.
    git_repo = tmp_path / "real_git_repo"
    git_repo.mkdir()
    subprocess.run(["git", "init", str(git_repo)], check=True, capture_output=True)
    sub = git_repo / "nested" / "dir"
    sub.mkdir(parents=True)
    assert timeline_hook.resolve_repo_root([str(sub)]) == git_repo.resolve()


def test_timeline_locked_force_backup_ref_and_stop_dedup(
    tmp_path: Path,
    isolated_data_dir: Path,
):
    from common import acquire_lock, release_lock

    repo = tmp_path / "repo_locked"
    repo.mkdir()
    (repo / "f.txt").write_text("v1\n", encoding="utf-8")

    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-lock-01",
        event="PreToolUse",
        tool_name="edit_file",
    )
    assert snap0 is not None

    # Stop with unchanged working tree deduplicates.
    assert (
        timeline_hook.handle_hook_event(
            {
                "hookEventName": "Stop",
                "conversationId": "sess-lock-01",
                "workspacePaths": [str(repo)],
            },
            data_dir=isolated_data_dir,
        )
        == {}
    )
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-lock-01")
    assert len(_read_jsonl(paths["jsonl_file"])) == 1

    # Holding lock_file and calling capture_snapshot(force=True, pin_backup_ref=True, locked=True)
    # must succeed without O_EXCL self-deadlock and pin refs/better-agy/backups/<id>.
    assert acquire_lock(paths["lock_file"]) is True
    try:
        backup = timeline_hook.capture_snapshot(
            repo,
            isolated_data_dir,
            session_id="sess-lock-01",
            event="pre-restore-backup",
            force=True,
            pin_backup_ref=True,
            locked=True,
        )
    finally:
        release_lock(paths["lock_file"])

    assert backup is not None
    assert backup["seq"] == 1
    assert backup["parent_id"] == snap0["id"]
    ref_check = subprocess.run(
        [
            "git",
            "--git-dir",
            str(paths["git_dir"]),
            "show-ref",
            "--verify",
            f"refs/better-agy/backups/{backup['id']}",
        ],
        capture_output=True,
        text=True,
    )
    assert ref_check.returncode == 0
    assert ref_check.stdout.strip().startswith(backup["commit_sha"])


def test_timeline_cli_list_show_diff(
    tmp_path: Path,
    isolated_data_dir: Path,
    capsys: pytest.CaptureFixture[str],
):
    repo = tmp_path / "cli_proj"
    repo.mkdir()
    (repo / "a.txt").write_text("line1\n", encoding="utf-8")

    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-cli-001",
        event="PreToolUse",
        tool_name="edit_file",
        summary="initial",
    )
    assert snap0 is not None

    (repo / "a.txt").write_text("line1\nline2\n", encoding="utf-8")
    (repo / "b.txt").write_text("beta\n", encoding="utf-8")
    snap1 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-cli-001",
        event="PostToolUse",
        tool_name="write_file",
        summary="add b.txt",
    )
    assert snap1 is not None

    listed = timeline_cli.list_snapshots(repo, isolated_data_dir)
    assert len(listed) == 2
    assert {item["id"] for item in listed} == {snap0["id"], snap1["id"]}
    assert len(timeline_cli.list_snapshots(repo, isolated_data_dir, limit=1)) == 1

    shown = timeline_cli.show_snapshot(repo, isolated_data_dir, snap0["id"])
    assert shown["id"] == snap0["id"]
    assert shown["tree_sha"] == snap0["tree_sha"]

    # Mutate working tree after snap1 and verify diff against working-tree and against snap1.
    (repo / "a.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
    diff_wt = timeline_cli.diff_snapshot(
        repo, isolated_data_dir, snap0["id"], target="working-tree"
    )
    assert "+line3" in diff_wt
    assert "b.txt" in diff_wt

    diff_snap = timeline_cli.diff_snapshot(
        repo, isolated_data_dir, snap0["id"], target=snap1["id"]
    )
    assert "+line2" in diff_snap
    assert "+line3" not in diff_snap

    # Verify CLI main() subcommands.
    assert timeline_cli.main(["--repo", str(repo), "list"]) == 0
    out_list = capsys.readouterr().out
    assert snap0["id"] in out_list and snap1["id"] in out_list

    assert timeline_cli.main(["--repo", str(repo), "show", snap0["id"]]) == 0
    out_show = json.loads(capsys.readouterr().out)
    assert out_show["id"] == snap0["id"]

    assert timeline_cli.main(["--repo", str(repo), "diff", snap0["id"]]) == 0
    assert "+line3" in capsys.readouterr().out


def test_timeline_restore_dry_run_makes_no_changes(
    tmp_path: Path,
    isolated_data_dir: Path,
    capsys: pytest.CaptureFixture[str],
):
    repo = tmp_path / "dry_proj"
    repo.mkdir()
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")

    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-dry-001",
        event="PreToolUse",
        tool_name="edit_file",
    )
    assert snap0 is not None

    (repo / "a.txt").write_text("v2\n", encoding="utf-8")
    (repo / "post.txt").write_text("created later\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=keep\n", encoding="utf-8")

    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-dry-001")
    head_before = paths["head_file"].read_text(encoding="utf-8")
    entries_before = _read_jsonl(paths["jsonl_file"])
    refs_before = subprocess.run(
        ["git", "--git-dir", str(paths["git_dir"]), "show-ref"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    res = timeline_cli.restore_snapshot(
        repo, isolated_data_dir, snap0["id"], apply=False
    )
    assert res == {
        "applied": False,
        "target_id": snap0["id"],
        "backup_id": None,
        "deleted": ["post.txt"],
        "restored_tree": snap0["tree_sha"],
    }

    assert (repo / "a.txt").read_text(encoding="utf-8") == "v2\n"
    assert (repo / "post.txt").read_text(encoding="utf-8") == "created later\n"
    assert (repo / ".env").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert paths["head_file"].read_text(encoding="utf-8") == head_before
    assert _read_jsonl(paths["jsonl_file"]) == entries_before
    refs_after = subprocess.run(
        ["git", "--git-dir", str(paths["git_dir"]), "show-ref"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert refs_after == refs_before

    # CLI restore defaults to --dry-run.
    assert (
        timeline_cli.main(["--repo", str(repo), "restore", snap0["id"], "--dry-run"])
        == 0
    )
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["applied"] is False
    assert cli_out["deleted"] == ["post.txt"]


def test_timeline_restore_deletes_post_snapshot_tracked_only(
    tmp_path: Path,
    isolated_data_dir: Path,
):
    repo = tmp_path / "restore_proj"
    repo.mkdir()
    (repo / ".gitignore").write_text("ignored.log\n", encoding="utf-8")
    (repo / "a.txt").write_text("v1\n", encoding="utf-8")

    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-res-001",
        event="PreToolUse",
        tool_name="edit_file",
    )
    assert snap0 is not None

    sub = repo / "sub"
    sub.mkdir()
    (sub / "new_post.txt").write_text("post\n", encoding="utf-8")
    (repo / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
    (repo / "ignored.log").write_text("keep log\n", encoding="utf-8")
    (repo / "a.txt").write_text("v2\n", encoding="utf-8")

    snap1 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-res-001",
        event="PostToolUse",
        tool_name="write_file",
    )
    assert snap1 is not None

    res = timeline_cli.restore_snapshot(
        repo, isolated_data_dir, snap0["id"], apply=True
    )
    assert res["applied"] is True
    assert res["target_id"] == snap0["id"]
    assert res["backup_id"] is not None
    assert res["restored_tree"] == snap0["tree_sha"]
    assert res["deleted"] == ["sub/new_post.txt"]

    assert (repo / "a.txt").read_text(encoding="utf-8") == "v1\n"
    assert not (sub / "new_post.txt").exists()
    assert not sub.exists()
    assert (repo / ".env").read_text(encoding="utf-8") == "API_KEY=secret\n"
    assert (repo / "ignored.log").read_text(encoding="utf-8") == "keep log\n"

    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-res-001")
    ref_check = subprocess.run(
        [
            "git",
            "--git-dir",
            str(paths["git_dir"]),
            "show-ref",
            "--verify",
            f"refs/better-agy/backups/{res['backup_id']}",
        ],
        capture_output=True,
        text=True,
    )
    assert ref_check.returncode == 0


def test_timeline_restore_branches_parent_id_history(
    tmp_path: Path,
    isolated_data_dir: Path,
):
    repo = tmp_path / "branch_proj"
    repo.mkdir()
    target = repo / "doc.txt"

    target.write_text("state-0\n", encoding="utf-8")
    s0 = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-br-01", event="PreToolUse"
    )
    target.write_text("state-1\n", encoding="utf-8")
    s1 = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-br-01", event="PostToolUse"
    )
    target.write_text("state-2\n", encoding="utf-8")
    s2 = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-br-01", event="PostToolUse"
    )
    assert s0 and s1 and s2

    res = timeline_cli.restore_snapshot(repo, isolated_data_dir, s0["id"], apply=True)
    assert res["applied"] is True
    backup_id = res["backup_id"]
    assert backup_id is not None

    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-br-01")
    assert paths["head_file"].read_text(encoding="utf-8").strip() == s0["id"]

    entries_after_restore = _read_jsonl(paths["jsonl_file"])
    backup_entry = next(e for e in entries_after_restore if e["id"] == backup_id)
    assert backup_entry["event"] == "pre-restore-backup"
    assert backup_entry["parent_id"] == s2["id"]
    assert backup_entry["tree_sha"] == s2["tree_sha"]

    # Next edit branches from s0.
    target.write_text("state-3-branched\n", encoding="utf-8")
    s3 = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-br-01", event="PostToolUse"
    )
    assert s3 is not None
    assert s3["parent_id"] == s0["id"]

    all_ids = {e["id"] for e in _read_jsonl(paths["jsonl_file"])}
    assert {s0["id"], s1["id"], s2["id"], backup_id, s3["id"]}.issubset(all_ids)


def test_timeline_prune_removes_expired_sessions(
    tmp_path: Path,
    isolated_data_dir: Path,
    capsys: pytest.CaptureFixture[str],
):
    repo = tmp_path / "prune_proj"
    repo.mkdir()
    (repo / "main.py").write_text("print(1)\n", encoding="utf-8")

    # Active session (today)
    active = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-active",
        event="PreToolUse",
        pin_backup_ref=True,
    )
    assert active is not None

    # Expired session (15 days old)
    expired_snap = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-expired",
        event="PreToolUse",
    )
    assert expired_snap is not None
    old_ts = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    exp_paths = timeline_hook.get_timeline_paths(
        isolated_data_dir, repo, "sess-expired"
    )
    exp_entries = _read_jsonl(exp_paths["jsonl_file"])
    for entry in exp_entries:
        entry["timestamp"] = old_ts
    exp_paths["jsonl_file"].write_text(
        "".join(json.dumps(e) + "\n" for e in exp_entries), encoding="utf-8"
    )

    result = timeline_hook.prune_snapshots(
        repo, isolated_data_dir, session_id=None, days=14, keep=50
    )
    assert result["expired_sessions"] == 1
    assert result["kept_sessions"] == 1
    assert not exp_paths["jsonl_file"].exists()

    exp_ref = subprocess.run(
        [
            "git",
            "--git-dir",
            str(exp_paths["git_dir"]),
            "show-ref",
            "--verify",
            "refs/better-agy/sessions/sess-expired",
        ],
        capture_output=True,
    )
    assert exp_ref.returncode != 0

    active_paths = timeline_hook.get_timeline_paths(
        isolated_data_dir, repo, "sess-active"
    )
    assert active_paths["jsonl_file"].is_file()
    backup_ref = subprocess.run(
        [
            "git",
            "--git-dir",
            str(active_paths["git_dir"]),
            "show-ref",
            "--verify",
            f"refs/better-agy/backups/{active['id']}",
        ],
        capture_output=True,
    )
    assert backup_ref.returncode == 0

    assert timeline_cli.main(["--repo", str(repo), "prune", "--days", "14", "--keep", "50"]) == 0
    cli_prune = json.loads(capsys.readouterr().out)
    assert cli_prune["kept_sessions"] == 1


def test_timeline_cli_diff_and_dry_run_from_subdirectory(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "subdir_proj"
    sub = repo / "sub"
    sub.mkdir(parents=True)
    (repo / "root.txt").write_text("v1\n", encoding="utf-8")
    (sub / "nested.txt").write_text("n1\n", encoding="utf-8")

    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-subdir-01",
        event="PreToolUse",
        tool_name="edit_file",
    )
    assert snap0 is not None

    (repo / "root.txt").write_text("v2\n", encoding="utf-8")
    (sub / "added.txt").write_text("sub-new\n", encoding="utf-8")
    (repo / "top_added.txt").write_text("top-new\n", encoding="utf-8")

    monkeypatch.chdir(sub)

    diff_text = timeline_cli.diff_snapshot(
        repo, isolated_data_dir, snap0["id"], target="working-tree"
    )
    assert "root.txt" in diff_text
    assert "+v2" in diff_text
    assert "sub/added.txt" in diff_text
    assert "top_added.txt" in diff_text

    dry_res = timeline_cli.restore_snapshot(
        repo, isolated_data_dir, snap0["id"], apply=False
    )
    assert dry_res["applied"] is False
    assert dry_res["deleted"] == ["sub/added.txt", "top_added.txt"]


def test_timeline_capture_snapshot_and_hook_from_subdir_and_unrelated_cwd(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "cwd_proj"
    sub = repo / "sub"
    sub.mkdir(parents=True)
    (repo / "root.txt").write_text("root-v1\n", encoding="utf-8")
    (sub / "nested.txt").write_text("nested-v1\n", encoding="utf-8")

    # Subdirectory CWD must still capture repo-root-relative files (including root.txt).
    monkeypatch.chdir(sub)
    snap0 = timeline_hook.capture_snapshot(
        repo,
        isolated_data_dir,
        session_id="sess-cwd-01",
        event="PreToolUse",
        tool_name="edit_file",
    )
    assert snap0 is not None
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-cwd-01")
    tree0 = _ls_tree_names(paths["git_dir"], snap0["tree_sha"])
    assert {"root.txt", "sub/nested.txt"}.issubset(tree0)

    # Unrelated CWD (simulating hooks.json running from plugin root) must capture full repo tree.
    unrelated = tmp_path / "unrelated_plugin_root"
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    (repo / "root.txt").write_text("root-v2\n", encoding="utf-8")
    res = timeline_hook.handle_hook_event(
        {
            "hookEventName": "PostToolUse",
            "conversationId": "sess-cwd-01",
            "workspacePaths": [str(repo)],
            "toolCall": {"name": "edit_file", "args": {"TargetFile": str(repo / "root.txt")}},
        },
        data_dir=isolated_data_dir,
    )
    assert res == {}
    entries = _read_jsonl(paths["jsonl_file"])
    assert len(entries) == 2
    tree1 = _ls_tree_names(paths["git_dir"], entries[1]["tree_sha"])
    assert {"root.txt", "sub/nested.txt"}.issubset(tree1)
    assert "root.txt" in entries[1]["changed_files"]


def test_timeline_resolve_repo_root_ignores_inherited_git_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    git_repo = tmp_path / "git_proj"
    git_repo.mkdir()
    subprocess.run(["git", "init", str(git_repo)], check=True, capture_output=True)
    sub = git_repo / "nested" / "pkg"
    sub.mkdir(parents=True)

    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nonexistent_git_dir"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "nonexistent_work_tree"))
    assert timeline_hook.resolve_repo_root([str(sub)]) == git_repo.resolve()


def test_timeline_cli_main_catches_oserror(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    repo = tmp_path / "locked_proj"
    repo.mkdir()

    def _raise_locked(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError("file is locked by another process")

    monkeypatch.setattr(timeline_cli, "list_snapshots", _raise_locked)
    rc = timeline_cli.main(["--repo", str(repo), "list"])
    assert rc == 1
    assert "Error:" in capsys.readouterr().err


def test_run_git_timeout_param(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seen: list[Any] = []

    def _fake_run(cmd: Any, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(timeline_hook.subprocess, "run", _fake_run)
    timeline_hook._run_git(tmp_path, ["status"])
    timeline_hook._run_git(tmp_path, ["status"], timeout=None, extra_env={"X_TEST": "1"})
    assert seen[0]["timeout"] == 5.0
    assert seen[1]["timeout"] is None
    assert seen[1]["env"]["X_TEST"] == "1"


def test_hook_event_uses_short_lock_timeout(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "lock_proj"
    repo.mkdir()
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        timeline_hook, "capture_snapshot", lambda *a, **kw: calls.append(kw)
    )
    for event in ("PostToolUse", "Stop"):
        timeline_hook.handle_hook_event(
            {
                "hookEventName": event,
                "conversationId": "sess-lock-123456",
                "workspacePaths": [str(repo)],
                "toolCall": {"name": "edit_file", "args": {"TargetFile": "a.py"}},
            },
            data_dir=isolated_data_dir,
        )
    assert [c["lock_timeout"] for c in calls] == [1.0, 1.0]



def test_hook_event_logs_failure_and_stays_fail_open(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "log_proj"
    repo.mkdir()

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(timeline_hook, "capture_snapshot", _boom)
    out = timeline_hook.handle_hook_event(
        {
            "hookEventName": "Stop",
            "conversationId": "sess-log-123456",
            "workspacePaths": [str(repo)],
        },
        data_dir=isolated_data_dir,
    )
    assert out == {}
    log = (isolated_data_dir / "timeline.log").read_text(encoding="utf-8")
    assert "Stop RuntimeError: boom" in log


def test_timeline_heads_are_per_session(tmp_path: Path, isolated_data_dir: Path):
    repo = tmp_path / "heads_proj"
    repo.mkdir()
    target = repo / "f.txt"

    def cap(sid: str, text: str, event: str = "PostToolUse") -> dict[str, Any]:
        target.write_text(text, encoding="utf-8")
        snap = timeline_hook.capture_snapshot(
            repo, isolated_data_dir, session_id=sid, event=event
        )
        assert snap is not None
        return snap

    a0 = cap("sess-head-A", "a0\n", "PreToolUse")
    b0 = cap("sess-head-B", "b0\n", "PreToolUse")
    cap("sess-head-A", "a1\n")
    b1 = cap("sess-head-B", "b1\n")
    assert b0["seq"] == 0 and a0["seq"] == 0
    assert b1["parent_id"] == b0["id"]


def test_timeline_snapshot_refs_bounded_and_unchained(
    tmp_path: Path, isolated_data_dir: Path
):
    repo = tmp_path / "refs_proj"
    repo.mkdir()
    target = repo / "f.txt"
    sid = "sess-refs-01"
    snaps = []
    for i in range(5):
        target.write_text(f"v{i}\n", encoding="utf-8")
        snap = timeline_hook.capture_snapshot(
            repo,
            isolated_data_dir,
            session_id=sid,
            event="PreToolUse" if i == 0 else "PostToolUse",
        )
        assert snap is not None
        snaps.append(snap)
        timeline_hook.prune_snapshots(
            repo, isolated_data_dir, session_id=sid, keep=3
        )

    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, sid)
    git = ["git", "--git-dir", str(paths["git_dir"])]
    refs = subprocess.run(
        [*git, "for-each-ref", "--format=%(refname)", "refs/better-agy/snaps/"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    kept_ids = [e["id"] for e in _read_jsonl(paths["jsonl_file"])]
    assert kept_ids == [snaps[0]["id"], snaps[3]["id"], snaps[4]["id"]]
    assert sorted(refs) == sorted(f"refs/better-agy/snaps/{i}" for i in kept_ids)

    parents = subprocess.run(
        [*git, "rev-list", "--parents", "-n1", snaps[4]["commit_sha"]],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert parents == [snaps[4]["commit_sha"]]

    res = timeline_cli.restore_snapshot(repo, isolated_data_dir, kept_ids[1], apply=True)
    assert res["applied"] is True
    assert target.read_text(encoding="utf-8") == "v3\n"


def test_prune_skips_gc_when_ref_sync_fails(
    tmp_path: Path,
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    repo = tmp_path / "gc_proj"
    repo.mkdir()
    sid = "sess-gc-0001"
    (repo / "f.txt").write_text("v0\n", encoding="utf-8")
    assert timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id=sid, event="PreToolUse"
    )
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, sid)
    entries = _read_jsonl(paths["jsonl_file"])
    for seq in (1, 2):
        entries.append({**entries[0], "id": f"{sid[:8]}-{seq:04d}", "seq": seq})
    entries[2]["commit_sha"] = "0123456789abcdef0123456789abcdef01234567"
    timeline_hook._write_jsonl_entries(paths["jsonl_file"], entries)

    calls: list[list[str]] = []
    real = timeline_hook._run_git

    def spy(git_dir: Path, args: list[str], **kw: Any) -> Any:
        calls.append(args)
        return real(git_dir, args, **kw)

    monkeypatch.setattr(timeline_hook, "_run_git", spy)
    res = timeline_hook.prune_snapshots(repo, isolated_data_dir, session_id=sid, keep=2)
    assert res["pruned_entries"] == 1
    assert any(a[:1] == ["update-ref"] for a in calls)
    assert not any(a[:1] == ["gc"] for a in calls)


def test_filter_resolves_each_directory_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path / "many_proj"
    (repo / "a" / "b").mkdir(parents=True)
    names = []
    for i in range(50):
        (repo / "a" / "b" / f"f{i:02d}.txt").write_text("x\n", encoding="utf-8")
        names.append(f"a/b/f{i:02d}.txt")

    calls = 0
    orig_resolve = Path.resolve

    def counting_resolve(self: Path, strict: bool = False) -> Path:
        nonlocal calls
        calls += 1
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", counting_resolve)
    assert timeline_hook.filter_snapshot_paths(names, repo) == names
    # Per-file resolve made 5,000-file workspaces miss the 10 s hook timeout.
    assert calls <= 3


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows-only")
def test_filter_rejects_files_under_junction_to_outside(tmp_path: Path):
    repo = tmp_path / "jn_proj"
    repo.mkdir()
    (repo / "ok.txt").write_text("ok\n", encoding="utf-8")
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "leak.txt").write_text("leak\n", encoding="utf-8")
    # Junctions need no privilege; the target stays inside tmp_path, so any cleanup
    # that follows the junction stays in the sandbox.
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(repo / "jn"), str(outside)],
        check=True,
        capture_output=True,
    )
    assert timeline_hook.filter_snapshot_paths(["ok.txt", "jn/leak.txt"], repo) == ["ok.txt"]


def test_capture_snapshots_paths_longer_than_max_path(
    tmp_path: Path, isolated_data_dir: Path
):
    repo = tmp_path / "long_proj"
    # over 260 chars: Git for Windows needs core.longpaths
    deep = repo.joinpath(*["d" * 50] * 5)
    try:
        deep.mkdir(parents=True)
        (deep / "long.txt").write_text("x\n", encoding="utf-8")
    except OSError:
        pytest.skip("OS long path support is disabled")

    snap = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-long-01", event="PreToolUse"
    )
    assert snap is not None
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-long-01")
    rel = (deep / "long.txt").relative_to(repo).as_posix()
    assert rel in _ls_tree_names(paths["git_dir"], snap["tree_sha"])


def test_capture_tolerates_file_deleted_mid_capture(
    tmp_path: Path, isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path / "race_proj"
    repo.mkdir()
    (repo / "keep.txt").write_text("k\n", encoding="utf-8")
    (repo / "gone.txt").write_text("g\n", encoding="utf-8")

    real_filter = timeline_hook.filter_snapshot_paths

    def filter_then_delete(*args: Any, **kwargs: Any) -> list[str]:
        result = real_filter(*args, **kwargs)
        # the agent deletes it between listing and update-index
        (repo / "gone.txt").unlink()
        return result

    monkeypatch.setattr(timeline_hook, "filter_snapshot_paths", filter_then_delete)
    snap = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-race-01", event="PreToolUse"
    )
    assert snap is not None
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-race-01")
    assert _ls_tree_names(paths["git_dir"], snap["tree_sha"]) == {"keep.txt"}


def test_capture_recovers_from_stale_index_lock(
    tmp_path: Path, isolated_data_dir: Path
):
    repo = tmp_path / "lock_proj"
    repo.mkdir()
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, "sess-stale-01")
    paths["base_dir"].mkdir(parents=True)
    # left behind by a git killed on our subprocess timeout
    Path(f"{paths['index_file']}.lock").write_bytes(b"")

    snap = timeline_hook.capture_snapshot(
        repo, isolated_data_dir, session_id="sess-stale-01", event="PreToolUse"
    )
    assert snap is not None
    assert "a.txt" in _ls_tree_names(paths["git_dir"], snap["tree_sha"])


def test_capture_skips_too_large_workspace_and_logs_once(
    tmp_path: Path, isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    # State transition: over cap (logged once) -> recheck window -> under cap -> byte cap.
    repo = tmp_path / "big_proj"
    repo.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (repo / name).write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(timeline_hook, "MAX_SNAPSHOT_FILES", 2)
    sid = "sess-big-000001"
    payload = {
        "hookEventName": "PostToolUse",
        "conversationId": sid,
        "workspacePaths": [str(repo)],
        "toolCall": {"name": "write_file", "args": {}},
    }
    paths = timeline_hook.get_timeline_paths(isolated_data_dir, repo, sid)
    log = isolated_data_dir / "timeline.log"

    assert timeline_hook.handle_hook_event(payload, data_dir=isolated_data_dir) == {}
    assert not paths["jsonl_file"].exists()
    assert paths["too_large_file"].is_file()
    assert log.read_text(encoding="utf-8").count(" skipped ") == 1

    # Inside the recheck window the hook skips without listing the workspace again.
    git_calls: list[list[str]] = []
    real_run_git = timeline_hook._run_git

    def spy(git_dir: Path, args: list[str], **kw: Any) -> Any:
        git_calls.append(args)
        return real_run_git(git_dir, args, **kw)

    monkeypatch.setattr(timeline_hook, "_run_git", spy)
    assert timeline_hook.handle_hook_event(payload, data_dir=isolated_data_dir) == {}
    assert not any(args[0] == "ls-files" for args in git_calls)
    assert log.read_text(encoding="utf-8").count(" skipped ") == 1

    # Forced captures (pre-restore backup) ignore the caps.
    assert (
        timeline_hook.capture_snapshot(
            repo, isolated_data_dir, session_id="sess-big-force", event="Stop", force=True
        )
        is not None
    )

    # After the window, a workspace back under the cap is captured again.
    (repo / "c.txt").unlink()
    os.utime(paths["too_large_file"], (0, 0))
    assert timeline_hook.handle_hook_event(payload, data_dir=isolated_data_dir) == {}
    assert len(_read_jsonl(paths["jsonl_file"])) == 1
    assert not paths["too_large_file"].exists()

    # The byte cap skips too and logs again: it is a new skip episode.
    monkeypatch.setattr(timeline_hook, "MAX_SNAPSHOT_BYTES", 3)
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    assert timeline_hook.handle_hook_event(payload, data_dir=isolated_data_dir) == {}
    assert len(_read_jsonl(paths["jsonl_file"])) == 1
    assert log.read_text(encoding="utf-8").count(" skipped ") == 2
