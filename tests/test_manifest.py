import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

ALLOWED_V1_KEYS = {
    "$schema",
    "name",
    "displayName",
    "version",
    "description",
    "author",
    "license",
    "keywords",
    "homepage",
    "repository",
    "bugs",
    "categories",
    "engines",
    "skills",
    "commands",
    "agents",
    "hooks",
    "mcpServers",
    "rules",
    "scripts",
}

EXPECTED_MATCHER = (
    "write_file|edit_file|run_command|apply_edits|run_checks|call_mcp_tool"
)

WATERMARK_PATTERNS = [
    re.compile(
        r"Co-Authored-By:\s*(Claude|Gemini|Copilot|Cursor|Codex|Antigravity|Anthropic|OpenAI|Google|AI)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"Generated\s+(with|by)\s+(Claude|Gemini|Antigravity|Copilot|Cursor|Codex|AI)\b",
        re.IGNORECASE,
    ),
    re.compile(r"noreply@(anthropic|openai)\.com", re.IGNORECASE),
    re.compile(r"claude\.ai/code", re.IGNORECASE),
]

EMOJI_PATTERN = re.compile(
    r"[\u23E9-\u23FA\u2600-\u27BF\U0001F300-\U0001FAFF]"
)

EMOJI_EXEMPT_FILES = {
    REPO_ROOT / "AGENTS.md",
    REPO_ROOT / "skills" / "commit" / "SKILL.md",
}


def _iter_repo_deliverable_files():
    candidate_paths = [
        REPO_ROOT / ".gitattributes",
        REPO_ROOT / "plugin.json",
        REPO_ROOT / "hooks.json",
        REPO_ROOT / "README.md",
        REPO_ROOT / "AGENTS.md",
    ]
    for folder in (
        REPO_ROOT / "scripts",
        REPO_ROOT / "tests",
        REPO_ROOT / "skills",
    ):
        if folder.is_dir():
            for path in folder.rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    candidate_paths.append(path)
    return [p for p in candidate_paths if p.is_file()]


def _iter_string_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _iter_string_values(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_string_values(item)


def test_plugin_json_strict_schema_and_no_ai_watermarks():
    plugin_path = REPO_ROOT / "plugin.json"
    assert plugin_path.is_file(), "plugin.json must exist at repo root"
    data = json.loads(plugin_path.read_text(encoding="utf-8"))

    assert data["$schema"] == "https://antigravity.google/schemas/v1/plugin.json"
    assert data["name"] == "better-agy"
    assert data["displayName"] == "Better Agy"
    assert data["version"] == "0.1.0"
    assert (
        data["description"]
        == "Adaptive statusline, Gitmoji Conventional Commits workflow, turn-end narrator, and isolated git timeline snapshots for Antigravity CLI."
    )
    assert data["author"] == "Marcelo Rivera"
    assert data["license"] == "MIT"
    assert data["keywords"] == [
        "statusline",
        "git",
        "commits",
        "narrator",
        "timeline",
    ]
    assert "logo" not in data
    assert set(data.keys()) <= ALLOWED_V1_KEYS

    for text in _iter_string_values(data):
        assert "\\" not in text

    assert (REPO_ROOT / "AGENTS.md").is_file()
    assert not (REPO_ROOT / "DESIGN.md").exists()
    assert not (REPO_ROOT / "docs" / "AGENTS.md").exists()

    for file_path in _iter_repo_deliverable_files():
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        for pattern in WATERMARK_PATTERNS:
            assert not pattern.search(content), (
                f"AI watermark matched {pattern.pattern} in {file_path}"
            )


def test_hooks_json_antigravity_flat_schema():
    hooks_path = REPO_ROOT / "hooks.json"
    assert hooks_path.is_file(), "hooks.json must exist at repo root"
    raw_text = hooks_path.read_text(encoding="utf-8")
    assert "${PLUGIN_ROOT}" not in raw_text

    data = json.loads(raw_text)
    assert "hooks" not in data
    assert set(data.keys()) == {"better-agy"}

    cfg = data["better-agy"]
    for event_name in ("PreToolUse", "PostToolUse"):
        entries = cfg[event_name]
        assert isinstance(entries, list) and len(entries) == 1
        assert entries[0]["matcher"] == EXPECTED_MATCHER
        hook_list = entries[0]["hooks"]
        assert isinstance(hook_list, list) and len(hook_list) == 1
        for hook in hook_list:
            assert hook["type"] == "command"
            assert hook["command"].startswith('"./scripts/pyrun.cmd" ./scripts/')
            assert hook["command"].endswith("timeline_hook.py")
            assert hook["timeout"] == 10
            assert "\\" not in hook["command"]

    stop_list = cfg["Stop"]
    assert isinstance(stop_list, list) and len(stop_list) == 2
    expected_stop_scripts = ("timeline_hook.py", "narrator_hook.py")
    for hook, expected_script in zip(stop_list, expected_stop_scripts):
        assert hook["type"] == "command"
        assert hook["command"].startswith('"./scripts/pyrun.cmd" ./scripts/')
        assert hook["command"].endswith(expected_script)
        assert hook["timeout"] == 10
        assert "\\" not in hook["command"]


def test_gitattributes_forces_lf_on_pyrun():
    pyrun_path = REPO_ROOT / "scripts" / "pyrun.cmd"
    assert pyrun_path.is_file(), "scripts/pyrun.cmd must exist"
    raw_bytes = pyrun_path.read_bytes()
    assert b"\r\n" not in raw_bytes

    text = raw_bytes.decode("utf-8")
    lowered = text.lower()
    assert "goto :" not in lowered
    assert "call :" not in lowered

    gitattributes_path = REPO_ROOT / ".gitattributes"
    assert gitattributes_path.is_file(), ".gitattributes must exist"
    lines = [
        line.strip()
        for line in gitattributes_path.read_text(encoding="utf-8").splitlines()
    ]
    assert "scripts/pyrun.cmd text eol=lf" in lines


def _invoke_pyrun(pyrun: Path, script: Path, counter: Path, env: dict[str, str]):
    if os.name == "nt":
        cmd = ["cmd", "/c", str(pyrun), str(script), str(counter)]
    else:
        cmd = [shutil.which("sh") or "/bin/sh", str(pyrun), str(script), str(counter)]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)


def test_pyrun_launcher_single_execution_and_override(tmp_path: Path):
    pyrun = REPO_ROOT / "scripts" / "pyrun.cmd"
    assert pyrun.is_file(), "scripts/pyrun.cmd must exist"

    target_script = tmp_path / "counter_exit7.py"
    target_script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "p = Path(sys.argv[1])\n"
        "with p.open('a', encoding='utf-8') as fh:\n"
        "    fh.write('tick\\n')\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )

    counter1 = tmp_path / "counter1.txt"
    env1 = os.environ.copy()
    env1["BETTER_AGY_PYTHON"] = sys.executable
    proc1 = _invoke_pyrun(pyrun, target_script, counter1, env1)
    assert proc1.returncode == 7, f"stderr={proc1.stderr} stdout={proc1.stdout}"
    assert len(counter1.read_text(encoding="utf-8").splitlines()) == 1

    data_dir = Path(os.environ["BETTER_AGY_DATA_DIR"])
    invalid_py = tmp_path / "missing_dir" / "nonexistent_python.exe"
    (data_dir / "python_path").write_text(str(invalid_py) + "\n", encoding="utf-8")

    counter2 = tmp_path / "counter2.txt"
    env2 = os.environ.copy()
    env2.pop("BETTER_AGY_PYTHON", None)
    proc2 = _invoke_pyrun(pyrun, target_script, counter2, env2)
    assert proc2.returncode == 7, f"stderr={proc2.stderr} stdout={proc2.stdout}"
    assert len(counter2.read_text(encoding="utf-8").splitlines()) == 1


def test_pyrun_falls_back_to_cache_python_path_when_plugin_data_unmigrated(tmp_path: Path):
    pyrun = REPO_ROOT / "scripts" / "pyrun.cmd"
    assert pyrun.is_file(), "scripts/pyrun.cmd must exist"

    target_script = tmp_path / "exit7.py"
    target_script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "with Path(sys.argv[1]).open('a', encoding='utf-8') as fh:\n"
        "    fh.write('tick\\n')\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )

    cache_root = tmp_path / "os_cache_root"
    cache_dir = cache_root / "better-agy"
    cache_dir.mkdir(parents=True)
    (cache_dir / "python_path").write_text(f"{sys.executable}\n", encoding="utf-8")

    unmigrated_plugin_data = tmp_path / "unmigrated_plugin_data"
    unmigrated_plugin_data.mkdir()
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()

    env = os.environ.copy()
    env.pop("BETTER_AGY_DATA_DIR", None)
    env.pop("BETTER_AGY_PYTHON", None)
    env["PLUGIN_DATA"] = str(unmigrated_plugin_data)
    env["LOCALAPPDATA"] = str(cache_root)
    env["XDG_CACHE_HOME"] = str(cache_root)
    env["PATH"] = str(empty_bin)

    counter = tmp_path / "cache_fallback_counter.txt"
    proc = _invoke_pyrun(pyrun, target_script, counter, env)
    assert proc.returncode == 7, f"stderr={proc.stderr} stdout={proc.stdout}"
    assert len(counter.read_text(encoding="utf-8").splitlines()) == 1


def test_pyrun_uses_data_dir_python_path_override(tmp_path: Path):
    pyrun = REPO_ROOT / "scripts" / "pyrun.cmd"
    target_script = tmp_path / "exit7.py"
    target_script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "with Path(sys.argv[1]).open('a', encoding='utf-8') as fh:\n"
        "    fh.write('tick\\n')\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )
    data_dir = Path(os.environ["BETTER_AGY_DATA_DIR"])
    (data_dir / "python_path").write_text(f"{sys.executable}\n", encoding="utf-8")
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()

    env = os.environ.copy()
    env.pop("BETTER_AGY_PYTHON", None)
    env["PATH"] = str(empty_bin)  # only the override can supply an interpreter

    counter = tmp_path / "override_counter.txt"
    proc = _invoke_pyrun(pyrun, target_script, counter, env)
    assert proc.returncode == 7, f"stderr={proc.stderr} stdout={proc.stdout}"
    assert len(counter.read_text(encoding="utf-8").splitlines()) == 1


def test_agy_plugin_validate_strict():
    # Root AGENTS.md is contributor documentation, intentionally not a plugin rule.
    proc = subprocess.run(
        ["agy", "plugin", "validate", "--json", "."],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr} stdout={proc.stdout}"
    payload = json.loads(proc.stdout)
    findings = [
        f
        for f in payload.get("findings", [])
        if f.get("severity") in {"error", "warning"}
    ]
    assert len(findings) == 1, findings
    assert findings[0].get("severity") == "warning"
    assert findings[0].get("file") == "AGENTS.md"
    assert str(findings[0].get("message", "")).startswith("never loaded")


def test_common_get_data_dir_eliminates_split_brain(monkeypatch, tmp_path: Path):
    import common

    monkeypatch.delenv("BETTER_AGY_DATA_DIR", raising=False)
    monkeypatch.delenv("PLUGIN_DATA", raising=False)
    cache_root = tmp_path / "os_cache"
    monkeypatch.setenv("LOCALAPPDATA", str(cache_root))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_root))

    assert common.get_plugin_root() == REPO_ROOT
    h1 = common.repo_hash(REPO_ROOT)
    h2 = common.repo_hash(REPO_ROOT / "scripts" / "..")
    assert len(h1) == 16 and h1 == h2

    os_cache_dir = common.get_os_cache_dir()
    os_cache_dir.mkdir(parents=True, exist_ok=True)
    (os_cache_dir / "narrator_state.json").write_text(
        json.dumps({"last_ts": 100}), encoding="utf-8"
    )
    (os_cache_dir / "settings_backup.json").write_text(
        json.dumps({"backup": True}), encoding="utf-8"
    )

    assert common.get_data_dir() == os_cache_dir

    plugin_data = tmp_path / "plugin_data"
    monkeypatch.setenv("PLUGIN_DATA", str(plugin_data))

    resolved = common.get_data_dir()
    assert resolved == plugin_data
    assert plugin_data.is_dir()
    assert json.loads(
        (plugin_data / "narrator_state.json").read_text(encoding="utf-8")
    ) == {"last_ts": 100}
    assert json.loads(
        (plugin_data / "settings_backup.json").read_text(encoding="utf-8")
    ) == {"backup": True}
    assert (os_cache_dir / "plugin_data_dir").read_text(
        encoding="utf-8"
    ).strip() == str(plugin_data)

    (plugin_data / "narrator_state.json").write_text(
        json.dumps({"last_ts": 999}), encoding="utf-8"
    )
    assert common.get_data_dir() == plugin_data
    assert json.loads(
        (plugin_data / "narrator_state.json").read_text(encoding="utf-8")
    ) == {"last_ts": 999}

    monkeypatch.delenv("PLUGIN_DATA", raising=False)
    assert common.get_data_dir() == plugin_data

    # BETTER_AGY_DATA_DIR takes precedence over PLUGIN_DATA.
    explicit_dir = tmp_path / "explicit_data"
    monkeypatch.setenv("PLUGIN_DATA", str(plugin_data))
    monkeypatch.setenv("BETTER_AGY_DATA_DIR", str(explicit_dir))
    assert common.get_data_dir() == explicit_dir

    # Invalid UTF-8 bytes in plugin_data_dir pointer fail safe without UnicodeDecodeError.
    monkeypatch.delenv("BETTER_AGY_DATA_DIR", raising=False)
    monkeypatch.delenv("PLUGIN_DATA", raising=False)
    (os_cache_dir / "plugin_data_dir").write_bytes(b"\xff\xfe\xfd")
    assert common.get_data_dir() == os_cache_dir

    monkeypatch.setenv("PLUGIN_DATA", str(plugin_data))
    assert common.get_data_dir() == plugin_data


def test_common_atomic_write_and_lock_stale_recovery(tmp_path: Path):
    import common

    json_path = tmp_path / "nested" / "state.json"
    common.atomic_write_json(json_path, {"ok": True, "text": "hola ñ"})
    assert common.read_json_safe(json_path) == {"ok": True, "text": "hola ñ"}
    assert common.read_json_safe(tmp_path / "missing.json", {"d": 1}) == {"d": 1}

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid", encoding="utf-8")
    assert common.read_json_safe(bad_json, {"fallback": True}) == {"fallback": True}

    lock_path = tmp_path / "locks" / "timeline.lock"
    assert common.acquire_lock(lock_path, stale_seconds=10.0, timeout_seconds=0.05)
    assert not common.acquire_lock(lock_path, stale_seconds=10.0, timeout_seconds=0.05)

    common.release_lock(lock_path)
    assert not lock_path.exists()

    assert common.acquire_lock(lock_path, stale_seconds=10.0, timeout_seconds=0.05)
    old_ts = time.time() - 60.0
    os.utime(lock_path, (old_ts, old_ts))
    assert common.acquire_lock(lock_path, stale_seconds=1.0, timeout_seconds=0.05)
    common.release_lock(lock_path)


def test_common_bounded_log_rotation_and_stdin_fail_open(tmp_path: Path, monkeypatch):
    import common

    common.configure_utf8_stdio()

    log_path = tmp_path / "logs" / "events.log"
    for i in range(12):
        common.append_bounded_log(
            log_path, f"evento-{i}-áéíóú-0123456789", max_bytes=200
        )

    assert log_path.stat().st_size <= 200
    content = log_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    assert "evento-11-áéíóú-0123456789" in lines
    assert all(not line.startswith("evento-0-") for line in lines)

    huge_log = tmp_path / "logs" / "huge.log"
    common.append_bounded_log(huge_log, "ñ" * 150, max_bytes=100)
    assert huge_log.stat().st_size <= 100
    decoded = huge_log.read_text(encoding="utf-8")
    assert decoded.endswith("\n")

    for raw_input in ("", "   \n", "{malformed", "[]", '"string"', "123"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(raw_input))
        assert common.read_stdin_json() == {}

    monkeypatch.setattr(sys, "stdin", io.StringIO('{"event": "Stop"}'))
    assert common.read_stdin_json() == {"event": "Stop"}


def _parse_skill_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw_text, re.DOTALL)
    assert match is not None, "SKILL.md must begin with YAML frontmatter"
    frontmatter_raw, body = match.group(1), match.group(2)
    parsed: dict[str, str] = {}
    for line in frontmatter_raw.splitlines():
        if not line.strip():
            continue
        assert ":" in line, f"Invalid YAML frontmatter line: {line}"
        key, val = line.split(":", 1)
        cleaned = val.strip()
        if (
            len(cleaned) >= 2
            and cleaned[0] == cleaned[-1]
            and cleaned[0] in {'"', "'"}
        ):
            cleaned = cleaned[1:-1]
        parsed[key.strip()] = cleaned
    return parsed, body


def test_skills_frontmatter_and_cross_platform_rules():
    expected_skills = ("commit", "narrator", "timeline")
    for skill_name in expected_skills:
        skill_path = REPO_ROOT / "skills" / skill_name / "SKILL.md"
        raw = skill_path.read_text(encoding="utf-8")
        fm, body = _parse_skill_frontmatter(raw)

        assert fm.get("name") == skill_name
        desc = fm.get("description", "")
        assert 1 <= len(desc) <= 1024
        assert desc.startswith("Use when")
        assert "\\" not in raw
        assert "${PLUGIN_ROOT}" not in raw
        assert body.strip()

        if skill_name in {"narrator", "timeline"}:
            assert not EMOJI_PATTERN.search(raw), f"Unexpected emoji in {skill_path}"

    commit_body = (REPO_ROOT / "skills" / "commit" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "docs/AGENTS.md" in commit_body
    assert "commitlint" in commit_body
    assert "git log" in commit_body
    assert "statusline, commit, narrator, timeline" not in commit_body
    for forbidden in ("--no-verify", "--amend", "git push", "Co-Authored-By"):
        assert forbidden in commit_body
    assert "git diff --staged" in commit_body
    assert "git add" in commit_body
    assert "git commit" in commit_body
    assert "BREAKING CHANGE:" in commit_body

    narrator_body = (REPO_ROOT / "skills" / "narrator" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "python ../../scripts/narrator_toggle.py" in narrator_body
    assert "python3" in narrator_body
    assert "../../scripts/install_statusline.py" in narrator_body
    assert "--set-python" in narrator_body
    assert "narrator.log" in narrator_body
    assert "narrator_state.json" in narrator_body
    assert "narrator_runtime.json" in narrator_body
    assert "`spd-say`/`espeak-ng`" in narrator_body
    assert "`espeak`" not in narrator_body
    assert "/espeak`" not in narrator_body
    assert "pyrun.cmd" not in narrator_body

    timeline_body = (REPO_ROOT / "skills" / "timeline" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "python ../../scripts/timeline_cli.py" in timeline_body
    assert "python3" in timeline_body
    for subcmd in ("list", "show", "diff", "restore", "--dry-run", "--apply", "prune"):
        assert subcmd in timeline_body

    readme_path = REPO_ROOT / "README.md"
    readme_text = readme_path.read_text(encoding="utf-8")
    assert "\\" not in readme_text
    assert "${PLUGIN_ROOT}" not in readme_text
    assert not EMOJI_PATTERN.search(readme_text)
    for required in (
        "agy plugin install .",
        "scripts/install_statusline.py --install",
        "--set-python",
        "--uninstall",
        "/commit",
        "/narrator",
        "/timeline",
        "agy plugin disable better-agy",
        "AGENTS.md",
    ):
        assert required in readme_text

    for deliverable in _iter_repo_deliverable_files():
        content = deliverable.read_text(encoding="utf-8", errors="ignore")
        for pattern in WATERMARK_PATTERNS:
            assert not pattern.search(content), (
                f"AI watermark matched {pattern.pattern} in {deliverable}"
            )
        if deliverable not in EMOJI_EXEMPT_FILES:
            assert not EMOJI_PATTERN.search(content), (
                f"Decorative emoji found in {deliverable}"
            )


def test_agents_md_fits_agy_rule_limit():
    # agy truncates workspace rules at 24,000 bytes; detail lives in docs/ (see AGENTS.md pointers).
    size = (REPO_ROOT / "AGENTS.md").stat().st_size
    assert size < 24_000, size
    for doc in ("docs/compliance/SEGURIDAD.md", "docs/git-flow.md", "docs/calidad.md"):
        assert (REPO_ROOT / doc).is_file(), doc
