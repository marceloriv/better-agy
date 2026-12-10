---
name: narrator
description: Use when enabling, disabling, checking status, or troubleshooting the turn-end voice narrator or Python runtime configuration.
---

# Turn-End Narrator

Control and diagnose the `better-agy` turn-end voice narrator through its bundled CLI scripts. Never invoke bare script paths, never call the hook launcher directly from a skill, never use plugin-root environment variable templates or backslashes, and never hand-edit `hooks.json` or `python_path`.

## Commands

Resolve all script paths relative to this skill's directory (`skills/narrator/`):

- **Windows (primary):**
  - Enable: `python ../../scripts/narrator_toggle.py on`
  - Disable: `python ../../scripts/narrator_toggle.py off`
  - Status: `python ../../scripts/narrator_toggle.py status`
- **Unix (macOS / Linux):**
  - Enable: `python3 ../../scripts/narrator_toggle.py on`
  - Disable: `python3 ../../scripts/narrator_toggle.py off`
  - Status: `python3 ../../scripts/narrator_toggle.py status`

## Runtime Behavior

- **Trigger:** Runs only on `Stop` hook events (`stop_hook_active` is checked to avoid recursion).
- **Default state:** `off` until explicitly turned `on` via `narrator_toggle.py`.
- **Cooldown:** Enforces a 3-second cooldown between spoken responses.
- **Sanitization:** Extracts the latest `PLANNER_RESPONSE` from the transcript and deterministically cleans it to `<= 200` characters (strips code fences, inline code, markdown formatting, URLs, and file paths).
- **Audio output:** Spawns native OS TTS asynchronously in the background (`System.Speech` on Windows, `say` on macOS, `spd-say`/`espeak-ng`/`espeak` on Linux).

## Troubleshooting

All narrator files live inside the canonical data directory (`PLUGIN_DATA` when set, otherwise the OS cache directory):

- `narrator_state.json` — persisted toggle state (`{"schema_version": 1, "enabled": true|false}`).
- `narrator_runtime.json` — `last_spoken_at` timestamp and per-transcript byte offsets.
- `narrator.log` — bounded event log recording `[spoken]`, `[cooldown]`, and `[no-tts]` outcomes.

If Python `>= 3.10` resolution fails (for example due to a WindowsApps alias or virtualenv shim), persist a validated interpreter instead of editing files by hand:

```bash
python ../../scripts/install_statusline.py --set-python <python-cmd-or-path>
```

Use `python3` instead of `python` on Unix.
