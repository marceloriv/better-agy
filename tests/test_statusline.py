import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_statusline_null_fields_and_worktree_head(tmp_path: Path):
    import statusline

    repo_root = tmp_path / "repo"
    nested = repo_root / "src" / "pkg"
    nested.mkdir(parents=True)
    git_dir = repo_root / ".git"
    git_dir.mkdir()
    (git_dir / "HEAD").write_text("ref: refs/heads/feature/ui-fix\n", encoding="utf-8")

    assert statusline.resolve_git_branch(nested) == "feature/ui-fix"

    # Detached HEAD returns 7-char SHA
    (git_dir / "HEAD").write_text("abcdef1234567890abcdef1234567890abcdef12\n", encoding="utf-8")
    assert statusline.resolve_git_branch(nested) == "abcdef1"

    # Worktree .git file with relative gitdir:
    wt_root = tmp_path / "worktree"
    wt_nested = wt_root / "sub"
    wt_nested.mkdir(parents=True)
    actual_wt_git = tmp_path / "bare" / "worktrees" / "wt1"
    actual_wt_git.mkdir(parents=True)
    (actual_wt_git / "HEAD").write_text("ref: refs/heads/develop\n", encoding="utf-8")
    (wt_root / ".git").write_text("gitdir: ../bare/worktrees/wt1\n", encoding="utf-8")
    assert statusline.resolve_git_branch(wt_nested) == "develop"

    # Outside git repo returns None
    outside = tmp_path / "plain_dir"
    outside.mkdir()
    assert statusline.resolve_git_branch(outside) is None
    assert statusline.resolve_git_branch(None) is None

    # Defensive rendering with null/zero fields
    payload = {
        "model": None,
        "context_window": {
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "context_window_size": 0,
            "current_usage": None,
        },
        "vcs": {"type": "git"},
        "workspace": {"current_dir": str(wt_nested)},
    }
    rendered = statusline.render_statusline(
        payload, cached_usage=None, now=1000.0, ascii_only=True, terminal_width=120
    )
    stripped = _strip_ansi(rendered)
    assert "develop | ctx -------- 0% (0/0)  5h -------- -- | 7d -- | narrator:off" == stripped
    assert "agy" not in stripped


def test_statusline_conversation_title_utf8_and_fail_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import statusline

    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    payload = {
        "model": {"id": "gemini-2.5-pro", "display_name": "Gemini 2.5 Pro (High)"},
        "conversation_title": "Corrección crítica en caché",
        "context_window": {
            "context_window_size": 100000,
            "current_usage": {
                "input_tokens": 20000,
                "cache_creation_input_tokens": 5000,
                "cache_read_input_tokens": 10000,
                "output_tokens": 5000,
            },
        },
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.9},
            "gemini-weekly": {"remaining_fraction": 0.75},
        },
        "workspace": {"current_dir": str(repo)},
        "terminal_width": 120,
    }
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload, ensure_ascii=False)))

    rc = statusline.main([])
    out = capsys.readouterr().out
    assert rc == 0
    assert out.startswith("main · ctx ")
    assert "Gemini 2.5 Pro" not in out
    assert "Corrección" not in out
    assert "40% (40k/100k)" in out
    assert "○ narrator off" in out

    # Malformed JSON fails open with "" and exit 0
    monkeypatch.setattr(sys, "stdin", io.StringIO("{not valid json"))
    rc_bad = statusline.main([])
    out_bad = capsys.readouterr().out
    assert rc_bad == 0
    assert out_bad == ""

    # Empty stdin fails open with "" and exit 0
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    rc_empty = statusline.main([])
    out_empty = capsys.readouterr().out
    assert rc_empty == 0
    assert out_empty == ""


def test_statusline_context_thresholds_and_accessibility_markers(
    monkeypatch: pytest.MonkeyPatch,
):
    import statusline

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("BETTER_AGY_ASCII", raising=False)

    def make_payload(pct: float) -> dict:
        return {
            "model": {"display_name": "Claude Sonnet 4"},
            "context_window": {
                "context_window_size": 100000,
                "used_percentage": pct,
                "total_input_tokens": int(pct * 1000),
                "total_output_tokens": 0,
            },
            "quota": {
                "3p-5h": {"remaining_fraction": 0.5},
                "3p-weekly": {"remaining_fraction": 0.5},
            },
        }

    normal = statusline.render_statusline(make_payload(59.0), terminal_width=80)
    warn = statusline.render_statusline(make_payload(60.0), terminal_width=80)
    warn_edge = statusline.render_statusline(make_payload(85.0), terminal_width=80)
    crit = statusline.render_statusline(make_payload(86.0), terminal_width=80)

    # TrueColor AA palette: primary #E5E7EB bold, muted #9CA3AF, empty #6B7280,
    # normal #2DD4BF, warning #F59E0B, critical #FB7185 + "!"
    assert "\x1b[1;38;2;229;231;235m" in normal
    assert "\x1b[38;2;156;163;175m" in normal
    assert "\x1b[38;2;107;114;128m" in normal
    assert "\x1b[38;2;45;212;191m" in normal and "!" not in _strip_ansi(normal)
    assert "\x1b[38;2;245;158;11m" in warn and "!" not in _strip_ansi(warn)
    assert "\x1b[38;2;245;158;11m" in warn_edge and "!" not in _strip_ansi(warn_edge)
    assert "\x1b[38;2;251;113;133m" in crit and "86%!" in _strip_ansi(crit)

    # NO_COLOR disables ANSI while keeping "!" accessibility marker
    monkeypatch.setenv("NO_COLOR", "1")
    no_color_crit = statusline.render_statusline(make_payload(86.0), terminal_width=80)
    assert "\x1b[" not in no_color_crit
    assert "86%!" in no_color_crit

    # No decorative emojis in statusline output
    for sample in (normal, warn, crit, no_color_crit):
        assert all(ord(ch) < 0x1F300 for ch in _strip_ansi(sample))


def test_statusline_quota_gemini_vs_3p_and_stale_cache():
    import statusline

    gemini_payload = {
        "model": {"display_name": "Gemini 2.5 Flash (Low)"},
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.82},
            "gemini-weekly": {"remaining_fraction": 0.44},
            "3p-5h": {"remaining_fraction": 0.1},
            "3p-weekly": {"remaining_fraction": 0.1},
        },
    }
    assert statusline._resolve_quota_details(gemini_payload, None, now=1000.0)[:3] == (82, 44, False)

    null_model_payload = {"model": None, "quota": gemini_payload["quota"]}
    assert statusline._resolve_quota_details(null_model_payload, None, now=1000.0)[:3] == (82, 44, False)

    claude_payload = {
        "model": {"display_name": "Claude Opus 4 (Max)"},
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.99},
            "gemini-weekly": {"remaining_fraction": 0.99},
            "3p-5h": {"remaining_fraction": 0.18},
            "3p-weekly": {"remaining_fraction": 0.31},
        },
    }
    assert statusline._resolve_quota_details(claude_payload, None, now=1000.0)[:3] == (18, 31, False)

    rendered_gemini = _strip_ansi(
        statusline.render_statusline(gemini_payload, now=1000.0, terminal_width=80)
    )
    assert "Gemini 2.5 Flash" not in rendered_gemini
    assert "5h 82% · 7d 44%" in rendered_gemini

    rendered_claude = _strip_ansi(
        statusline.render_statusline(claude_payload, now=1000.0, terminal_width=80)
    )
    assert "Claude Opus 4" not in rendered_claude
    assert "5h 18% · 7d 31%" in rendered_claude

    # Single missing or disabled bucket renders "--"
    partial_payload = {
        "model": "Claude Sonnet 4",
        "quota": {
            "3p-5h": {"remaining_fraction": 0.5, "disabled": True},
            "3p-weekly": {"remaining_fraction": 0.31},
        },
    }
    rendered_partial = _strip_ansi(
        statusline.render_statusline(partial_payload, ascii_only=True, terminal_width=80)
    )
    assert "5h -- | 7d 31%" in rendered_partial

    # Missing stdin quota falls back to cached_usage; age > 300s sets is_stale=True and appends "~"
    no_quota_payload = {"model": "Claude Sonnet 4 (Medium)"}
    cached = {
        "schema_version": 1,
        "fetched_at": 100.0,
        "buckets": {
            "3p-5h": {"remaining_fraction": 0.18},
            "3p-weekly": {"remaining_fraction": 0.31},
        },
    }
    assert statusline._resolve_quota_details(no_quota_payload, cached, now=350.0)[:3] == (18, 31, False)
    assert statusline._resolve_quota_details(no_quota_payload, cached, now=401.0)[:3] == (18, 31, True)

    rendered_stale = _strip_ansi(
        statusline.render_statusline(
            no_quota_payload, cached_usage=cached, now=401.0, ascii_only=False, terminal_width=80
        )
    )
    assert "5h 18% · 7d 31%~" in rendered_stale


def test_statusline_refresh_usage_writes_schema_version_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import statusline

    lock_path = tmp_path / "usage_refresh.lock"
    lock_path.write_text("1234\n", encoding="utf-8")

    # Failure path: agy fails -> lock is retained for 30s TTL cooldown
    def fail_run(*args, **kwargs):
        raise FileNotFoundError("agy not found")

    monkeypatch.setattr(subprocess, "run", fail_run)
    rc_fail = statusline.refresh_usage_cache(tmp_path)
    assert rc_fail != 0
    assert lock_path.exists()
    assert not (tmp_path / "usage_cache.json").exists()

    # Success path: agy usage --json returns valid schema -> cache written and lock released
    agy_output = {
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini",
                        "buckets": [
                            {
                                "id": "gemini-5h",
                                "window": "5h",
                                "remaining_fraction": 0.72,
                                "reset_time": "2026-12-10T23:00:00Z",
                                "reset_in_seconds": 4694,
                            },
                            {
                                "id": "gemini-weekly",
                                "window": "7d",
                                "remaining_fraction": 0.64,
                            },
                        ],
                    },
                    {
                        "name": "Third Party",
                        "buckets": [
                            {
                                "id": "3p-5h",
                                "window": "5h",
                                "remaining_fraction": 0.55,
                            }
                        ],
                    },
                ]
            },
        }
    }

    seen: list[float | None] = []

    def ok_run(*args, **kwargs):
        seen.append(kwargs.get("timeout"))
        return subprocess.CompletedProcess(
            args=args[0], returncode=0, stdout=json.dumps(agy_output), stderr=""
        )

    monkeypatch.setattr(subprocess, "run", ok_run)
    rc_ok = statusline.refresh_usage_cache(tmp_path)
    assert rc_ok == 0
    # agy usage --json takes 7-12 s; the timeout must allow it but stay under the lock TTL.
    assert 12 < seen[0] < statusline._USAGE_LOCK_TTL
    assert not lock_path.exists()

    cache_file = tmp_path / "usage_cache.json"
    assert cache_file.is_file()
    cache_data = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cache_data["schema_version"] == 1
    assert isinstance(cache_data["fetched_at"], float)
    assert cache_data["buckets"]["gemini-5h"]["remaining_fraction"] == pytest.approx(0.72)
    assert cache_data["buckets"]["gemini-5h"]["reset_time"] == "2026-12-10T23:00:00Z"
    assert cache_data["buckets"]["gemini-5h"]["reset_in_seconds"] == 4694
    assert cache_data["buckets"]["3p-5h"]["remaining_fraction"] == pytest.approx(0.55)


def test_statusline_width_tiers_and_ascii_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import statusline

    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("BETTER_AGY_ASCII", raising=False)

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/develop\n", encoding="utf-8")

    payload = {
        "model": {"display_name": "Claude Sonnet 4 (XHigh)"},
        "context_window": {
            "context_window_size": 200000,
            "current_usage": {
                "input_tokens": 50000,
                "cache_creation_input_tokens": 10000,
                "cache_read_input_tokens": 15000,
                "output_tokens": 5000,
            },
        },
        "quota": {
            "3p-5h": {"remaining_fraction": 0.8},
            "3p-weekly": {"remaining_fraction": 0.6},
        },
        "workspace": {"current_dir": str(repo)},
    }

    wide = statusline.render_statusline(payload, terminal_width=110)
    assert (
        wide
        == "develop · ctx ━━━───── 40% (80k/200k)"
        "  5h ━━━━━━── 80% · 7d 60% · ○ narrator off"
    )

    medium = statusline.render_statusline(payload, terminal_width=80)
    assert medium == "develop · ctx ━━━───── 40%  5h 80% · 7d 60% · ○ narrator off"

    narrow = statusline.render_statusline(payload, terminal_width=50)
    assert narrow == "ctx 40% · 5h 80% · 7d 60%"

    for tier_out in (wide, medium, narrow):
        assert "Claude Sonnet 4" not in tier_out

    no_branch_payload = {k: v for k, v in payload.items() if k != "workspace"}
    wide_no_branch = statusline.render_statusline(no_branch_payload, terminal_width=110)
    assert (
        wide_no_branch
        == "ctx ━━━───── 40% (80k/200k)"
        "  5h ━━━━━━── 80% · 7d 60% · ○ narrator off"
    )
    medium_no_branch = statusline.render_statusline(no_branch_payload, terminal_width=80)
    assert medium_no_branch == "ctx ━━━───── 40%  5h 80% · 7d 60% · ○ narrator off"
    assert "Claude Sonnet 4" not in wide_no_branch
    assert "Claude Sonnet 4" not in medium_no_branch

    # BETTER_AGY_ASCII=1 replaces glyphs only while keeping TrueColor ANSI unless NO_COLOR is set
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("BETTER_AGY_ASCII", "1")
    wide_ascii_colored = statusline.render_statusline(
        payload, terminal_width=110, narrator_enabled=True
    )
    assert "\x1b[38;2;" in wide_ascii_colored
    wide_ascii = _strip_ansi(wide_ascii_colored)
    assert (
        wide_ascii
        == "develop | ctx ===----- 40% (80k/200k)"
        "  5h ======-- 80% | 7d 60% | narrator:on"
    )
    assert "Claude Sonnet 4" not in wide_ascii
    assert "━" not in wide_ascii and "─" not in wide_ascii and "·" not in wide_ascii

    # Exact 8-char context rails at 0% and 100% in both ASCII and Unicode modes
    monkeypatch.setenv("NO_COLOR", "1")
    zero_payload = {**payload, "context_window": {"context_window_size": 200000, "used_percentage": 0.0}}
    full_payload = {**payload, "context_window": {"context_window_size": 200000, "used_percentage": 100.0}}
    assert "ctx -------- 0%" in statusline.render_statusline(zero_payload, terminal_width=110)
    assert "ctx ======== 100%!" in statusline.render_statusline(full_payload, terminal_width=110)

    monkeypatch.delenv("BETTER_AGY_ASCII", raising=False)
    assert "ctx ──────── 0%" in statusline.render_statusline(zero_payload, terminal_width=110)
    assert "ctx ━━━━━━━━ 100%!" in statusline.render_statusline(full_payload, terminal_width=110)


def test_statusline_narrow_truncation_preserves_reset_and_marker(
    monkeypatch: pytest.MonkeyPatch,
):
    import statusline

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("BETTER_AGY_ASCII", raising=False)

    payload = {
        "model": {"display_name": "Claude Opus 4"},
        "context_window": {
            "context_window_size": 100000,
            "used_percentage": 88.0,
        },
        "quota": {
            "3p-5h": {"remaining_fraction": 0.18},
            "3p-weekly": {"remaining_fraction": 0.31},
        },
    }

    # Defensive cap max(20, terminal_width - 2): terminal_width=22 -> cap 20 ("ctx 88%! · 5h 18% · 7d 31%" is 26 chars)
    out = statusline.render_statusline(payload, terminal_width=22)
    stripped = _strip_ansi(out)
    assert len(stripped) <= 20
    assert out.endswith("\x1b[0m")
    assert "\x1b" not in stripped
    assert "88%!" in stripped

    # Also verify terminal_width=32 keeps <=30 stripped and retains "!" + reset
    out32 = statusline.render_statusline(payload, terminal_width=32)
    stripped32 = _strip_ansi(out32)
    assert len(stripped32) <= 30
    assert out32.endswith("\x1b[0m")
    assert "88%!" in stripped32


def test_statusline_debug_stdin_writes_file_not_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import statusline

    monkeypatch.setenv("BETTER_AGY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BETTER_AGY_DEBUG_STDIN", "1")
    monkeypatch.setenv("NO_COLOR", "1")

    payload = {
        "model": {"display_name": "Gemini 2.5 Pro"},
        "context_window": {"context_window_size": 100000, "used_percentage": 25.0},
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.9},
            "gemini-weekly": {"remaining_fraction": 0.8},
        },
        "terminal_width": 80,
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))

    rc = statusline.main([])
    out = capsys.readouterr().out
    assert rc == 0
    lines = out.strip().splitlines()
    assert len(lines) == 1
    assert "ctx ━━────── 25%  5h 90% · 7d 80% · ○ narrator off" == lines[0]
    assert "Gemini 2.5 Pro" not in lines[0]

    dump_file = tmp_path / "last_statusline_stdin.json"
    assert dump_file.is_file()
    assert json.loads(dump_file.read_text(encoding="utf-8")) == payload

    # Also verify --dump-stdin works without BETTER_AGY_DEBUG_STDIN
    monkeypatch.delenv("BETTER_AGY_DEBUG_STDIN", raising=False)
    dump_file.unlink()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    rc2 = statusline.main(["--dump-stdin"])
    assert rc2 == 0
    assert dump_file.is_file()
    out2 = capsys.readouterr().out.strip().splitlines()
    assert len(out2) == 1


def test_statusline_background_refresh_spawn_and_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import statusline

    monkeypatch.setenv("BETTER_AGY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "80")

    spawned: list[tuple[list[str], dict]] = []

    def fake_popen(cmd, **kwargs):
        spawned.append((cmd, kwargs))

        class _DummyProc:
            pid = 9999

        return _DummyProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    payload = {
        "model": {"display_name": "Claude Sonnet 4"},
        "context_window": {
            "context_window_size": 2_000_000,
            "total_input_tokens": 1_500_000,
            "total_output_tokens": 0,
            "current_usage": None,
        },
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    rc1 = statusline.main([])
    out1 = capsys.readouterr().out
    assert rc1 == 0
    assert "75%" in out1
    assert len(spawned) == 1
    assert spawned[0][0][-1] == "--refresh-usage"
    assert spawned[0][1]["stdin"] == subprocess.DEVNULL
    assert spawned[0][1]["close_fds"] is True
    assert (tmp_path / "usage_refresh.lock").exists()

    # Second call while lock is active within 30s TTL must NOT spawn another child
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    rc2 = statusline.main([])
    _ = capsys.readouterr()
    assert rc2 == 0
    assert len(spawned) == 1

    # Also test 1.5M formatting directly
    pct, used_s, max_s = statusline.extract_context_metrics(payload)
    assert pct == pytest.approx(75.0)
    assert used_s == "1.5M"
    assert max_s == "2.0M"

    # --refresh-usage CLI dispatch returns 1 when agy fails
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError("agy")))
    assert statusline.main(["--refresh-usage"]) == 1


def test_install_statusline_sets_stack_with_default_and_backs_up_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import shlex

    import common
    import install_statusline

    assert install_statusline.DEFAULT_SETTINGS_PATH == (
        Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    )
    base_py = install_statusline.resolve_base_python()
    assert isinstance(base_py, str) and len(base_py) > 0

    # OS-safe quoting check for both Windows (unquoted / 8.3 short paths) and POSIX (shlex.quote)
    script_path = common.get_plugin_root() / "scripts" / "statusline.py"
    with monkeypatch.context() as mp:
        mp.setattr(os, "name", "nt")
        clean_script = Path(r"C:\better-agy\scripts\statusline.py")
        nt_cmd = install_statusline.build_statusline_command(r"C:\Python312\python.exe", clean_script)
        assert nt_cmd == r"C:\Python312\python.exe C:\better-agy\scripts\statusline.py"
        assert '"' not in nt_cmd

        mp.setattr(os, "name", "posix")
        posix_cmd = install_statusline.build_statusline_command("/usr/bin/python 3", script_path)
        assert posix_cmd == f"'/usr/bin/python 3' {shlex.quote(script_path.as_posix())}"

    # Case 1: Existing settings.json with unrelated keys + existing statusLine
    settings_path = tmp_path / "cli" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    initial_settings = {
        "model": "gemini-2.5-pro",
        "permissions": {"allow": ["read_file"]},
        "statusLine": {},
    }
    settings_path.write_text(json.dumps(initial_settings), encoding="utf-8")
    backup_dir = tmp_path / "backup"

    updated = install_statusline.install_statusline(
        settings_path, backup_dir, python_exe=sys.executable
    )
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["model"] == "gemini-2.5-pro"
    assert saved["permissions"] == {"allow": ["read_file"]}
    expected_cmd = install_statusline.build_statusline_command(sys.executable, script_path)
    assert saved["statusLine"] == {
        "type": "command",
        "command": expected_cmd,
        "enabled": True,
        "stack_with_default": True,
    }
    assert updated["statusLine"] == saved["statusLine"]

    backup_file = backup_dir / "settings_backup.json"
    assert backup_file.is_file()
    backup_data = json.loads(backup_file.read_text(encoding="utf-8"))
    assert backup_data == {
        "schema_version": 1,
        "had_status_line": True,
        "previous_status_line": {},
    }

    # Re-installing must NOT overwrite write-once backup
    install_statusline.install_statusline(
        settings_path, backup_dir, python_exe=r"C:\other\python.exe"
    )
    assert json.loads(backup_file.read_text(encoding="utf-8")) == backup_data

    # Case 2: Missing settings.json is created with had_status_line=False backup
    fresh_settings = tmp_path / "fresh" / "settings.json"
    fresh_backup = tmp_path / "fresh_backup"
    install_statusline.install_statusline(fresh_settings, fresh_backup)
    assert fresh_settings.is_file()
    fresh_saved = json.loads(fresh_settings.read_text(encoding="utf-8"))
    assert fresh_saved["statusLine"]["stack_with_default"] is True
    assert fresh_saved["statusLine"]["enabled"] is True
    assert json.loads((fresh_backup / "settings_backup.json").read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "had_status_line": False,
        "previous_status_line": None,
    }


def test_uninstall_statusline_restores_previous_statusline_preserving_edits(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    import install_statusline

    settings_path = tmp_path / "settings.json"
    backup_dir = tmp_path / "backup"
    previous_sl = {"type": "command", "command": "custom-status", "enabled": True}
    settings_path.write_text(
        json.dumps({"model": "gemini-2.5-pro", "statusLine": previous_sl}),
        encoding="utf-8",
    )

    install_statusline.install_statusline(settings_path, backup_dir, python_exe=sys.executable)

    # User mutates another key post-install
    current = json.loads(settings_path.read_text(encoding="utf-8"))
    current["theme"] = "dark"
    current["model"] = "claude-sonnet-4"
    settings_path.write_text(json.dumps(current), encoding="utf-8")

    install_statusline.uninstall_statusline(settings_path, backup_dir)
    restored = json.loads(settings_path.read_text(encoding="utf-8"))
    assert restored["theme"] == "dark"
    assert restored["model"] == "claude-sonnet-4"
    assert restored["statusLine"] == previous_sl

    # When had_status_line was False, uninstall removes statusLine and preserves edits
    no_sl_settings = tmp_path / "no_sl.json"
    no_sl_backup = tmp_path / "no_sl_backup"
    no_sl_settings.write_text(json.dumps({"model": "gemini-2.5-flash"}), encoding="utf-8")
    install_statusline.install_statusline(no_sl_settings, no_sl_backup, python_exe=sys.executable)
    cur2 = json.loads(no_sl_settings.read_text(encoding="utf-8"))
    cur2["added_after"] = 42
    no_sl_settings.write_text(json.dumps(cur2), encoding="utf-8")

    install_statusline.uninstall_statusline(no_sl_settings, no_sl_backup)
    restored2 = json.loads(no_sl_settings.read_text(encoding="utf-8"))
    assert restored2 == {"model": "gemini-2.5-flash", "added_after": 42}

    # Without backup: remove only when command references better-agy/statusline.py
    orphan_settings = tmp_path / "orphan.json"
    empty_backup = tmp_path / "empty_backup"
    orphan_settings.write_text(
        json.dumps(
            {
                "keep": True,
                "statusLine": {"type": "command", "command": "python ./scripts/statusline.py"},
            }
        ),
        encoding="utf-8",
    )
    install_statusline.uninstall_statusline(orphan_settings, empty_backup)
    assert json.loads(orphan_settings.read_text(encoding="utf-8")) == {"keep": True}

    foreign_settings = tmp_path / "foreign.json"
    foreign_sl = {"type": "command", "command": "other-plugin-status"}
    foreign_settings.write_text(json.dumps({"statusLine": foreign_sl}), encoding="utf-8")
    install_statusline.uninstall_statusline(foreign_settings, empty_backup)
    assert json.loads(foreign_settings.read_text(encoding="utf-8")) == {"statusLine": foreign_sl}

    # CLI --install, --status, --uninstall dispatch
    cli_settings = tmp_path / "cli_settings.json"
    assert install_statusline.main(["--install", "--settings", str(cli_settings)]) == 0
    assert install_statusline.main(["--status", "--settings", str(cli_settings)]) == 0
    assert "installed" in capsys.readouterr().out.lower()
    assert install_statusline.main(["--uninstall", "--settings", str(cli_settings)]) == 0
    assert "statusLine" not in json.loads(cli_settings.read_text(encoding="utf-8"))


def test_set_python_override_writes_plugin_data_without_touching_hooks_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import common
    import install_statusline

    hooks_path = common.get_plugin_root() / "hooks.json"
    hooks_before = hooks_path.read_bytes()

    data_dir = tmp_path / "plugin_data"
    data_dir.mkdir()

    result_path = install_statusline.set_python_override(sys.executable, data_dir)
    assert hooks_path.read_bytes() == hooks_before
    assert result_path.is_file()

    py_path_file = data_dir / "python_path"
    assert py_path_file.is_file()
    raw_lines = py_path_file.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == 1
    assert raw_lines[0] == str(Path(sys.executable).resolve())

    assert not (data_dir / "config.json").exists()

    # Bare command name resolves via shutil.which
    with monkeypatch.context() as mp:
        mp.setattr(
            install_statusline.shutil,
            "which",
            lambda name: sys.executable if name == "python3" else None,
        )
        install_statusline.set_python_override("python3", data_dir)
        assert (data_dir / "python_path").read_text(encoding="utf-8").strip() == str(
            Path(sys.executable).resolve()
        )

    # Reject Python < 3.10 (subprocess check returns non-zero)
    with monkeypatch.context() as mp:
        mp.setattr(
            install_statusline.subprocess,
            "run",
            lambda *a, **kw: subprocess.CompletedProcess(args=a[0], returncode=1, stdout="", stderr=""),
        )
        with pytest.raises(ValueError):
            install_statusline.set_python_override(sys.executable, data_dir)

    # Reject empty, multi-token, metacharacters (including quotes and %), non-existent, directory
    bad_inputs = [
        "",
        "   ",
        "py -3",
        f"{sys.executable} -u",
        'python"bad',
        "python'bad",
        r"%LOCALAPPDATA%\python.exe",
        "python;whoami",
        "python&echo",
        "python|cat",
        "python>out",
        "python$HOME",
        "python\necho",
        str(tmp_path),
        str(tmp_path / "does_not_exist_python.exe"),
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            install_statusline.set_python_override(bad, data_dir)

    # CLI --set-python rejects invalid input with non-zero exit code and accepts valid executable
    assert install_statusline.main(["--set-python", "py -3"]) != 0
    assert install_statusline.main(["--set-python", sys.executable]) == 0
    assert hooks_path.read_bytes() == hooks_before


def test_statusline_null_usage_buckets_nan_tokens_and_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import install_statusline
    import statusline

    assert statusline._extract_usage_buckets({"command": None}) is None
    assert statusline._extract_usage_buckets({"command": {"data": None}}) is None
    assert statusline._extract_usage_buckets({"command": {"data": {"groups": None}}}) is None

    nan = float("nan")
    inf = float("inf")
    assert statusline._is_number(nan) is False
    assert statusline._is_number(inf) is False
    assert statusline._to_int(nan) == 0
    assert statusline._to_int(inf) == 0

    nan_payload = {
        "model": {"display_name": "Gemini 2.5 Pro"},
        "context_window": {
            "context_window_size": nan,
            "used_percentage": nan,
            "current_usage": {
                "input_tokens": nan,
                "cache_creation_input_tokens": inf,
                "cache_read_input_tokens": 0,
                "output_tokens": 0,
            },
        },
        "quota": {
            "gemini-5h": {"remaining_fraction": nan},
            "gemini-weekly": {"remaining_fraction": inf},
        },
    }
    rendered = _strip_ansi(
        statusline.render_statusline(nan_payload, ascii_only=True, terminal_width=110)
    )
    assert "0%" in rendered
    assert "5h -------- -- | 7d --" in rendered

    # _resolve_terminal_width ignores bool True
    assert statusline._resolve_terminal_width({"terminal_width": 95}, True) == 95  # type: ignore[arg-type]

    # _resolve_workspace_dir falls back to cwd when current_dir is whitespace or non-string
    fallback_dir = tmp_path / "fallback_repo"
    fallback_dir.mkdir()
    assert (
        statusline._resolve_workspace_dir(
            {"workspace": {"current_dir": "   "}, "cwd": str(fallback_dir)}
        )
        == fallback_dir
    )
    assert (
        statusline._resolve_workspace_dir(
            {"workspace": {"current_dir": 123}, "cwd": str(fallback_dir)}
        )
        == fallback_dir
    )

    # _validate_python_candidate wraps resolve() OSError as ValueError and re-checks forbidden chars
    with monkeypatch.context() as mp:
        def _raise_oserror(self: Path, strict: bool = False) -> Path:
            raise OSError("broken symlink")

        mp.setattr(Path, "resolve", _raise_oserror)
        with pytest.raises(ValueError):
            install_statusline._validate_python_candidate(sys.executable)

    with monkeypatch.context() as mp:
        def _return_forbidden(self: Path, strict: bool = False) -> Path:
            return Path("C:/bad$dir/python.exe")

        mp.setattr(Path, "resolve", _return_forbidden)
        with pytest.raises(ValueError):
            install_statusline._validate_python_candidate(sys.executable)


def test_build_statusline_command_windows_8_3_short_path_and_errors(
    monkeypatch: pytest.MonkeyPatch,
):
    import ctypes
    import types

    import install_statusline

    monkeypatch.setattr(os, "name", "nt")

    mapping = {
        r"C:\Python 312\python.exe": r"C:\PYTHON~1\python.exe",
        r"C:\My Plugins\better-agy\scripts\statusline.py": r"C:\MYPLUG~1\better-agy\scripts\statusline.py",
        r"C:\No Short\python.exe": r"C:\No Short\python.exe",
    }

    def fake_get_short_path_name_w(long_path: str, buf, buf_len: int) -> int:
        short = mapping.get(long_path)
        if short is None:
            return 0
        if buf is None or buf_len == 0:
            return len(short) + 1
        buf.value = short
        return len(short)

    fake_windll = types.SimpleNamespace(
        kernel32=types.SimpleNamespace(GetShortPathNameW=fake_get_short_path_name_w)
    )
    monkeypatch.setattr(ctypes, "windll", fake_windll, raising=False)

    # Paths with spaces are converted to 8.3 short paths without quotes
    cmd = install_statusline.build_statusline_command(
        r"C:\Python 312\python.exe",
        Path(r"C:\My Plugins\better-agy\scripts\statusline.py"),
    )
    assert cmd == r"C:\PYTHON~1\python.exe C:\MYPLUG~1\better-agy\scripts\statusline.py"
    assert '"' not in cmd

    # If GetShortPathNameW returns a path that still contains spaces, raise ValueError
    with pytest.raises(ValueError):
        install_statusline.build_statusline_command(
            r"C:\No Short\python.exe",
            Path(r"C:\better-agy\scripts\statusline.py"),
        )

    # If GetShortPathNameW fails (returns 0), raise ValueError
    with pytest.raises(ValueError):
        install_statusline.build_statusline_command(
            r"C:\Missing Dir\python.exe",
            Path(r"C:\better-agy\scripts\statusline.py"),
        )


def test_statusline_5h_countdown_thresholds_and_live_narrator_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import statusline

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("BETTER_AGY_ASCII", raising=False)

    # 1) Direct reset_in_seconds -> ↻ 1h 18m (4694s) & ↻ 45m (2700s), plus 5h thresholds
    p_warn = {
        "model": {"display_name": "Gemini 4 Hydrogen (High)"},
        "context_window": {"context_window_size": 100000, "used_percentage": 20.0},
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.16, "reset_in_seconds": 4694},
            "gemini-weekly": {"remaining_fraction": 0.36},
        },
    }
    warn_colored = statusline.render_statusline(p_warn, terminal_width=110, narrator_enabled=True)
    assert "\x1b[38;2;245;158;11m" in warn_colored  # 16% is 15-40% warning
    assert "\x1b[38;2;45;212;191m" in warn_colored   # narrator on + ctx 20%
    warn_plain = _strip_ansi(warn_colored)
    assert "5h ━─────── 16% ↻ 1h 18m · 7d 36% · ● narrator on" in warn_plain

    p_45m = {
        "model": {"display_name": "Gemini 4 Hydrogen"},
        "context_window": {"context_window_size": 100000, "used_percentage": 20.0},
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.14, "reset_in_seconds": 2700},
            "gemini-weekly": {"remaining_fraction": 0.50},
        },
    }
    crit_colored = statusline.render_statusline(p_45m, terminal_width=90, narrator_enabled=False)
    assert "\x1b[38;2;251;113;133m" in crit_colored  # 14% < 15% critical
    crit_plain = _strip_ansi(crit_colored)
    assert "5h 14%! ↻ 45m · 7d 50% · ○ narrator off" in crit_plain

    # ASCII countdown uses "R "
    monkeypatch.setenv("BETTER_AGY_ASCII", "1")
    ascii_out = _strip_ansi(statusline.render_statusline(p_warn, terminal_width=100))
    assert "5h 16% R 1h 18m | 7d 36% | narrator:off" in ascii_out
    monkeypatch.delenv("BETTER_AGY_ASCII", raising=False)

    # 2) Fallback to reset_time ISO-8601 UTC vs `now`; omit if missing or delta <= 0
    monkeypatch.setenv("NO_COLOR", "1")
    p_iso = {
        "model": "Gemini 2.5 Pro",
        "context_window": {"context_window_size": 100000, "used_percentage": 10.0},
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.50, "reset_time": "2026-12-11T01:49:30Z"},
            "gemini-weekly": {"remaining_fraction": 0.80},
        },
    }
    # 2026-12-11T01:49:30Z minus 4694s -> 1h 18m remaining
    from datetime import datetime, timezone

    now_ts = datetime(2026, 12, 11, 1, 49, 30, tzinfo=timezone.utc).timestamp() - 4694
    iso_out = statusline.render_statusline(p_iso, now=now_ts, terminal_width=100)
    assert "5h 50% ↻ 1h 18m · 7d 80%" in iso_out

    # Past reset_time -> delta <= 0 -> omit countdown
    past_out = statusline.render_statusline(p_iso, now=now_ts + 5000.0, terminal_width=100)
    assert "↻" not in past_out
    assert "5h 50% · 7d 80%" in past_out

    # 3) Adapter main() reads live narrator_state.json from data dir
    p_main = {**p_warn, "terminal_width": 120}
    monkeypatch.setenv("BETTER_AGY_DATA_DIR", str(tmp_path))
    (tmp_path / "narrator_state.json").write_text(
        json.dumps({"schema_version": 1, "enabled": True}), encoding="utf-8"
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(p_main)))
    assert statusline.main([]) == 0
    out_on = capsys.readouterr().out
    assert "● narrator on" in out_on

    (tmp_path / "narrator_state.json").write_text(
        json.dumps({"schema_version": 1, "enabled": False}), encoding="utf-8"
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(p_main)))
    assert statusline.main([]) == 0
    out_off = capsys.readouterr().out
    assert "○ narrator off" in out_off



