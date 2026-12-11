import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_narrator_toggle_defaults_off_and_persists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import narrator_toggle

    assert narrator_toggle.get_narrator_enabled(tmp_path) is False

    state_file = tmp_path / "narrator_state.json"
    state_file.write_text("{corrupt json", encoding="utf-8")
    assert narrator_toggle.get_narrator_enabled(tmp_path) is False

    saved_on = narrator_toggle.set_narrator_enabled(True, tmp_path)
    assert saved_on == {"schema_version": 1, "enabled": True}
    assert json.loads(state_file.read_text(encoding="utf-8")) == saved_on
    assert narrator_toggle.get_narrator_enabled(tmp_path) is True

    saved_off = narrator_toggle.set_narrator_enabled(False, tmp_path)
    assert saved_off == {"schema_version": 1, "enabled": False}
    assert narrator_toggle.get_narrator_enabled(tmp_path) is False

    monkeypatch.setenv("BETTER_AGY_DATA_DIR", str(tmp_path))
    assert narrator_toggle.main(["on"]) == 0
    assert "on" in capsys.readouterr().out.lower()
    assert narrator_toggle.get_narrator_enabled(tmp_path) is True

    assert narrator_toggle.main(["status"]) == 0
    assert "on" in capsys.readouterr().out.lower()

    assert narrator_toggle.main(["off"]) == 0
    assert "off" in capsys.readouterr().out.lower()
    assert narrator_toggle.get_narrator_enabled(tmp_path) is False


def test_narrator_extract_last_planner_text_tail_seek_and_truncation(tmp_path: Path):
    import narrator_hook

    lines = [
        "{not valid json",
        json.dumps({"source": "USER", "type": "PLANNER_RESPONSE", "content": "Ignorar usuario"}),
        json.dumps({"source": "MODEL", "type": "TOOL_CALL", "content": "Ignorar tool"}),
        json.dumps(
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "content": "Primera respuesta.",
            }
        ),
        json.dumps(
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "content": [
                    {"type": "text", "text": "Bloque uno."},
                    {"type": "text", "text": "Bloque dos."},
                ],
            }
        ),
    ]
    assert narrator_hook.extract_planner_text_from_lines(lines) == "Bloque uno.\nBloque dos."

    transcript = tmp_path / "transcript.jsonl"
    assert narrator_hook.extract_last_planner_text(transcript) == ("", 0)

    # Build a multi-chunk transcript (> 64-byte chunks) with UTF-8 accents
    padding_records = [
        json.dumps({"source": "MODEL", "type": "TOOL_CALL", "content": f"step-{i}-" + ("x" * 40)})
        for i in range(6)
    ]
    first_planner = json.dumps(
        {
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "content": "Construcción inicial lista con éxito.",
        },
        ensure_ascii=False,
    )
    trailing_tool = json.dumps({"source": "MODEL", "type": "TOOL_OUTPUT", "content": "y" * 50})
    transcript.write_text(
        "\n".join([*padding_records, first_planner, trailing_tool]) + "\n",
        encoding="utf-8",
    )

    size_1 = transcript.stat().st_size
    text_1, offset_1 = narrator_hook.extract_last_planner_text(transcript, last_offset=0, chunk_size=64)
    assert text_1 == "Construcción inicial lista con éxito."
    assert offset_1 == size_1

    # No new bytes -> empty result, same offset
    assert narrator_hook.extract_last_planner_text(transcript, last_offset=offset_1, chunk_size=64) == (
        "",
        size_1,
    )

    # Append another planner response
    second_planner = json.dumps(
        {
            "source": "MODEL",
            "type": "PLANNER_RESPONSE",
            "content": [{"text": "Segunda actualización completada."}],
        },
        ensure_ascii=False,
    )
    with transcript.open("a", encoding="utf-8") as fh:
        fh.write(second_planner + "\n")

    size_2 = transcript.stat().st_size
    text_2, offset_2 = narrator_hook.extract_last_planner_text(
        transcript, last_offset=offset_1, chunk_size=64
    )
    assert text_2 == "Segunda actualización completada."
    assert offset_2 == size_2

    # Truncate file smaller than last_offset -> resets offset to 0
    short_planner = json.dumps(
        {"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Archivo reiniciado."},
        ensure_ascii=False,
    )
    transcript.write_text(short_planner + "\n", encoding="utf-8")
    size_3 = transcript.stat().st_size
    assert size_3 < offset_2
    text_3, offset_3 = narrator_hook.extract_last_planner_text(
        transcript, last_offset=offset_2, chunk_size=64
    )
    assert text_3 == "Archivo reiniciado."
    assert offset_3 == size_3


def test_narrator_utf8_and_sanitization():
    import narrator_hook

    raw = (
        "## Resumen final\n\n"
        "> Revisión de **producción** en [el panel](https://example.com/status?ok=1).\n"
        "Editado /etc/hosts, ~/config/app.toml, C:\\Users\\river\\proj\\app.py, src/pkg/core.py, "
        "`run_command()` y opciones a/b áéíóú ñ.\x00\x07\n"
        "```python\nprint('secreto')\n```\n"
        "Tercera oración debe quedar fuera."
    )
    cleaned = narrator_hook.sanitize_for_speech(raw, max_chars=200)
    assert "```" not in cleaned
    assert "print('secreto')" not in cleaned
    assert "run_command" not in cleaned
    assert "https://" not in cleaned
    assert "/etc/hosts" not in cleaned
    assert "~/config/app.toml" not in cleaned
    assert "C:\\Users" not in cleaned
    assert "src/pkg/core.py" not in cleaned
    assert "a/b" in cleaned
    assert "**" not in cleaned
    assert "##" not in cleaned
    assert "\x00" not in cleaned and "\x07" not in cleaned
    assert "Tercera oración" not in cleaned
    assert len(cleaned) <= 200

    # Sentence cap (2 sentences) and word-boundary truncation <= 200
    three_sentences = (
        "Primera oración corta. "
        "Segunda oración también corta. "
        "Tercera oración nunca debe sonar."
    )
    two_only = narrator_hook.sanitize_for_speech(three_sentences, max_chars=200)
    assert two_only == "Primera oración corta. Segunda oración también corta."

    long_sentence = " ".join(["palabra"] * 45) + "."
    capped = narrator_hook.sanitize_for_speech(long_sentence, max_chars=200)
    assert len(capped) <= 200
    assert capped.endswith("palabra")


def test_narrator_cooldown_and_stop_gates_and_tts_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    import narrator_hook
    import narrator_toggle

    # build_tts_command cross-platform matrix
    win_cmd = narrator_hook.build_tts_command("win32", "Hola mundo")
    assert win_cmd is not None
    assert win_cmd[0][0] == "powershell.exe"
    assert "-Command" in win_cmd[0]
    assert win_cmd[1] == "Hola mundo".encode("utf-8")

    wsl_cmd = narrator_hook.build_tts_command("linux", "Hola WSL", wsl_distro="Ubuntu")
    assert wsl_cmd is not None
    assert wsl_cmd[0][0] == "powershell.exe"
    assert wsl_cmd[1] == "Hola WSL".encode("utf-8")

    darwin_cmd = narrator_hook.build_tts_command("darwin", "Hola Mac")
    assert darwin_cmd == (["say", "--", "Hola Mac"], None)

    with monkeypatch.context() as mp:
        mp.setattr(narrator_hook.shutil, "which", lambda exe: "/usr/bin/spd-say" if exe == "spd-say" else None)
        assert narrator_hook.build_tts_command("linux", "Hola Linux") == (
            ["spd-say", "--", "Hola Linux"],
            None,
        )

    with monkeypatch.context() as mp:
        mp.setattr(narrator_hook.shutil, "which", lambda exe: "/usr/bin/espeak-ng" if exe == "espeak-ng" else None)
        assert narrator_hook.build_tts_command("linux", "Hola espeak") == (
            ["espeak-ng", "--", "Hola espeak"],
            None,
        )

    with monkeypatch.context() as mp:
        mp.setattr(narrator_hook.shutil, "which", lambda exe: None)
        assert narrator_hook.build_tts_command("linux", "Sin binario") is None

    # Transcript setup
    transcript = tmp_path / "session.jsonl"
    transcript.write_text(
        json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Turno uno listo."}) + "\n",
        encoding="utf-8",
    )

    spoken_calls: list[str] = []

    def fake_spawn(text: str) -> bool:
        spoken_calls.append(text)
        return True

    # Gate 1: narrator disabled by default -> no speech
    assert (
        narrator_hook.process_stop_event(
            {"hook_event_name": "Stop", "transcriptPath": str(transcript)},
            data_dir=tmp_path,
            now=1000.0,
            spawn_tts=fake_spawn,
        )
        == {}
    )
    assert spoken_calls == []

    narrator_toggle.set_narrator_enabled(True, tmp_path)

    # Gate 2: non-Stop event -> no speech
    assert (
        narrator_hook.process_stop_event(
            {"hook_event_name": "PreToolUse", "transcriptPath": str(transcript)},
            data_dir=tmp_path,
            now=1000.0,
            spawn_tts=fake_spawn,
        )
        == {}
    )
    assert spoken_calls == []

    # Gate 3: stop_hook_active=True -> no speech
    assert (
        narrator_hook.process_stop_event(
            {"hook_event_name": "Stop", "stop_hook_active": True, "transcriptPath": str(transcript)},
            data_dir=tmp_path,
            now=1000.0,
            spawn_tts=fake_spawn,
        )
        == {}
    )
    assert spoken_calls == []

    # First Stop event speaks and persists runtime + log
    res1 = narrator_hook.process_stop_event(
        {"hook_event_name": "Stop", "transcriptPath": str(transcript)},
        data_dir=tmp_path,
        now=1000.0,
        spawn_tts=fake_spawn,
    )
    assert res1 == {}
    assert spoken_calls == ["Turno uno listo."]

    offset_after_1 = transcript.stat().st_size
    runtime_1 = json.loads((tmp_path / "narrator_runtime.json").read_text(encoding="utf-8"))
    assert runtime_1["schema_version"] == 1
    assert runtime_1["last_spoken_at"] == pytest.approx(1000.0)
    assert runtime_1["offsets"][str(transcript)] == offset_after_1

    # Append second turn within 3s cooldown (now=1002.0) -> skips TTS, STILL advances offset
    with transcript.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Turno dos en cooldown."})
            + "\n"
        )
    offset_after_2 = transcript.stat().st_size

    res2 = narrator_hook.process_stop_event(
        {"hook_event_name": "Stop", "transcriptPath": str(transcript)},
        data_dir=tmp_path,
        now=1002.0,
        spawn_tts=fake_spawn,
    )
    assert res2 == {}
    assert spoken_calls == ["Turno uno listo."]
    runtime_2 = json.loads((tmp_path / "narrator_runtime.json").read_text(encoding="utf-8"))
    assert runtime_2["last_spoken_at"] == pytest.approx(1000.0)
    assert runtime_2["offsets"][str(transcript)] == offset_after_2

    # Third turn after cooldown (now=1003.5) -> speaks only turno tres (turno dos was skipped by offset)
    with transcript.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Turno tres listo."})
            + "\n"
        )
    res3 = narrator_hook.process_stop_event(
        {"hook_event_name": "Stop", "transcriptPath": str(transcript)},
        data_dir=tmp_path,
        now=1003.5,
        spawn_tts=fake_spawn,
    )
    assert res3 == {}
    assert spoken_calls == ["Turno uno listo.", "Turno tres listo."]

    # A different transcript replaces the stored offsets (no unbounded growth)
    other = tmp_path / "other.jsonl"
    other.write_text("", encoding="utf-8")
    narrator_hook.process_stop_event(
        {"hook_event_name": "Stop", "transcriptPath": str(other)},
        data_dir=tmp_path,
        now=1010.0,
        spawn_tts=fake_spawn,
    )
    runtime_3 = json.loads((tmp_path / "narrator_runtime.json").read_text(encoding="utf-8"))
    assert list(runtime_3["offsets"]) == [str(other)]

    log_lines = (tmp_path / "narrator.log").read_text(encoding="utf-8").splitlines()
    assert any("[spoken] Turno uno listo." in line for line in log_lines)
    assert any("[cooldown] Turno dos en cooldown." in line for line in log_lines)
    assert any("[spoken] Turno tres listo." in line for line in log_lines)

    # Detached spawn verification with Popen mock and BrokenPipeError tolerance
    popen_calls: list[tuple[list[str], dict]] = []

    class _FakeStdin:
        def __init__(self) -> None:
            self.written = bytearray()
            self.closed = False

        def write(self, data: bytes) -> int:
            self.written.extend(data)
            return len(data)

        def flush(self) -> None:
            raise BrokenPipeError("pipe closed early")

        def close(self) -> None:
            self.closed = True

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = _FakeStdin()

    def fake_popen(cmd, **kwargs):
        popen_calls.append((cmd, kwargs))
        return _FakeProc()

    with monkeypatch.context() as mp:
        mp.setattr(narrator_hook.sys, "platform", "win32")
        mp.setattr(narrator_hook.subprocess, "Popen", fake_popen)
        assert narrator_hook._spawn_tts("Prueba UTF-8 ñ") is True

    assert len(popen_calls) == 1
    cmd_used, kwargs_used = popen_calls[0]
    assert cmd_used[0] == "powershell.exe"
    assert kwargs_used["shell"] is False
    assert kwargs_used["stdin"] == subprocess.PIPE
    assert kwargs_used["stdout"] == subprocess.DEVNULL
    assert kwargs_used["stderr"] == subprocess.DEVNULL
    assert kwargs_used["close_fds"] is True
    if os.name == "nt":
        expected_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        assert kwargs_used["creationflags"] == expected_flags
    else:
        assert kwargs_used["start_new_session"] is True

    # Fail-open CLI main() on malformed stdin
    monkeypatch.setenv("BETTER_AGY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO("{not json"))
    assert narrator_hook.main([]) == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_narrator_agy_stop_gates_non_string_event_and_stdin_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import narrator_hook
    import narrator_toggle

    narrator_toggle.set_narrator_enabled(True, tmp_path)
    transcript = tmp_path / "gates.jsonl"
    transcript.write_text(
        json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Respuesta lista."})
        + "\n",
        encoding="utf-8",
    )

    spoken_calls: list[str] = []

    def fake_spawn(text: str) -> bool:
        spoken_calls.append(text)
        return True

    blocked_payloads = [
        {"hookEventName": "Stop", "continuationActive": True, "transcriptPath": str(transcript)},
        {"hookEventName": "Stop", "continuation_active": True, "transcriptPath": str(transcript)},
        {"hookEventName": "Stop", "stopHookActive": True, "transcriptPath": str(transcript)},
        {"hookEventName": "Stop", "terminationReason": "USER_CANCELED", "transcriptPath": str(transcript)},
        {"hookEventName": "Stop", "terminationReason": "ERROR", "transcriptPath": str(transcript)},
        {"hookEventName": "Stop", "termination_reason": "USER_CANCELED", "transcriptPath": str(transcript)},
        {"hookEventName": "Stop", "termination_reason": "ERROR", "transcriptPath": str(transcript)},
        {"hookEventName": 123, "transcriptPath": str(transcript)},
        {"hook_event_name": ["Stop"], "transcriptPath": str(transcript)},
    ]
    for payload in blocked_payloads:
        assert (
            narrator_hook.process_stop_event(
                payload, data_dir=tmp_path, now=1000.0, spawn_tts=fake_spawn
            )
            == {}
        )
    assert spoken_calls == []

    # Valid Stop event with normal terminationReason still speaks.
    assert (
        narrator_hook.process_stop_event(
            {
                "hookEventName": "Stop",
                "continuationActive": False,
                "terminationReason": "COMPLETE",
                "transcriptPath": str(transcript),
            },
            data_dir=tmp_path,
            now=1000.0,
            spawn_tts=fake_spawn,
        )
        == {}
    )
    assert spoken_calls == ["Respuesta lista."]

    # _spawn_tts always closes proc.stdin even when flush raises BrokenPipeError.
    spawned_procs: list[object] = []

    class _StdinCloseTracker:
        def __init__(self) -> None:
            self.closed = False

        def write(self, data: bytes) -> int:
            return len(data)

        def flush(self) -> None:
            raise BrokenPipeError("broken pipe")

        def close(self) -> None:
            self.closed = True

    class _ProcTracker:
        def __init__(self) -> None:
            self.stdin = _StdinCloseTracker()

    def fake_popen_tracker(cmd, **kwargs):
        proc = _ProcTracker()
        spawned_procs.append(proc)
        return proc

    with monkeypatch.context() as mp:
        mp.setattr(narrator_hook.sys, "platform", "win32")
        mp.setattr(narrator_hook.subprocess, "Popen", fake_popen_tracker)
        assert narrator_hook._spawn_tts("Cierre seguro") is True

    assert len(spawned_procs) == 1
    assert spawned_procs[0].stdin.closed is True

