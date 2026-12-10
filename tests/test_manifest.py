import json
import os
import re
import subprocess
import sys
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


def _iter_repo_deliverable_files():
    candidate_paths = [
        REPO_ROOT / ".gitattributes",
        REPO_ROOT / "plugin.json",
        REPO_ROOT / "hooks.json",
        REPO_ROOT / "docs" / "AGENTS.md",
    ]
    for folder in (REPO_ROOT / "scripts", REPO_ROOT / "tests"):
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

    assert not (REPO_ROOT / "AGENTS.md").exists()
    assert not (REPO_ROOT / "DESIGN.md").exists()
    assert (REPO_ROOT / "docs" / "AGENTS.md").is_file()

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
            assert "\\" not in hook["command"]

    stop_list = cfg["Stop"]
    assert isinstance(stop_list, list) and len(stop_list) == 2
    for hook in stop_list:
        assert hook["type"] == "command"
        assert hook["command"].startswith('"./scripts/pyrun.cmd" ./scripts/')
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
        cmd = ["sh", str(pyrun), str(script), str(counter)]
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


def test_agy_plugin_validate_strict():
    proc = subprocess.run(
        ["agy", "plugin", "validate", "--strict", "--json", "."],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr} stdout={proc.stdout}"
    payload = json.loads(proc.stdout)
    bad = [
        f
        for f in payload.get("findings", [])
        if f.get("severity") in {"error", "warning"}
    ]
    assert bad == []
