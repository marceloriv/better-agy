# better-agy

* **Author:** Marcelo Rivera
* **Date:** 2026-12-10

## Overview

`better-agy` es un plugin estándar para Antigravity CLI (`agy` v1.5.28+) escrito exclusivamente con la biblioteca estándar de Python 3 (>= 3.10), compatible con Windows, WSL2, Linux y macOS, sin dependencias externas ni firmas de IA. Agrupa cuatro capacidades independientes:

1. **Statusline adaptativo (`statusline.py`, `install_statusline.py`):** Barra apilada (`stack_with_default: true`) con medidor de contexto (8 bloques, porcentaje, tokens compactos y marcador textual `!` sobre 85%), cuotas del modelo activo (`5h` y `7d`) desde `stdin` con caché no bloqueante vía `agy usage --json` (TTL 5 min, marcador `~`), modelo corto y rama Git leída desde `.git/HEAD` sin subprocesos `git`, en 3 niveles de ancho y modo ASCII opcional (`BETTER_AGY_ASCII=1`).
2. **Skill de commits (`skills/commit/SKILL.md`):** Flujo interactivo estricto bajo Conventional Commits v1.0.0 + Gitmoji obligatorio, idioma español por defecto (o igualando el historial del repo), precedencia de scopes desacoplada del plugin, exclusión de secretos/artefactos y confirmaciones explícitas antes de `git add` y `git commit`.
3. **Narrador de cierre de turno (`narrator_hook.py`, `narrator_toggle.py`, `skills/narrator/SKILL.md`):** Hook exclusivamente en `Stop` (estado inicial `off`, cooldown de 3 s) que extrae el texto final desde `transcriptPath` (`source == "MODEL"`, `type == "PLANNER_RESPONSE"`), lo sanitiza a un máximo de 200 caracteres y lanza TTS nativo desacoplado en segundo plano, registrando el texto en `narrator.log`.
4. **Línea de tiempo reversible (`timeline_hook.py`, `timeline_cli.py`, `skills/timeline/SKILL.md`):** Snapshots automáticos con `--git-dir` aislado en `PLUGIN_DATA/timeline/<repo-hash>/repo.git` y metadatos JSONL, anclando el snapshot `#0` antes de la primera mutación (`PreToolUse`), registrando cambios en `PostToolUse` (`write_file|edit_file|run_command|apply_edits|run_checks`) y `Stop` con deduplicación por `write-tree`, retención de 50 snapshots por sesión y 14 días, y CLI segura (`list`, `show`, `diff`, `restore --dry-run`/`--apply`, `prune`).

## Analysis

La revisión paralela de siete revisores Goldfish sobre los hallazgos reales de Fase 0 (`agy` 1.5.28, Windows con `python` 3.15.0 y alias roto `python3.exe`, esquemas de `hooks.json`, `statusline.md` y `transcript.jsonl`) identificó cuatro bloqueadores que quedan resueltos mediante las decisiones de diseño cerradas a continuación.

### Resoluciones de arquitectura

1. **Portabilidad Python con `hooks.json` inmutable (`scripts/pyrun.cmd`):**
   - `hooks.json` permanece inmutable y declara `"./scripts/pyrun.cmd" ./scripts/<script>.py` (entre comillas para que `cmd /c` en Windows no interprete `/` como flag). `.gitattributes` fuerza terminadores `LF` en `scripts/pyrun.cmd` con bit ejecutable `+x`.
   - La sección batch de `scripts/pyrun.cmd` prohíbe `goto :label` y `call :label` (incompatibles con `eol=lf` en `cmd.exe`), usando evaluación lineal y `where.exe` filtrando `Microsoft\WindowsApps`.
   - `install_statusline.py --set-python <cmd>` resuelve y valida una única ruta ejecutable Python >= 3.10 y la guarda en un archivo plano de una sola línea (`python_path` dentro de la ruta canónica de datos, reflejado con `"schema_version": 1` en `config.json`).
   - Orden de resolución en `pyrun.cmd` (validando archivo ejecutable regular sin `eval`, sin metacaracteres ni concatenación de argumentos): `BETTER_AGY_PYTHON` -> `python_path` en la ruta canónica de datos -> `python3` (descartando `Microsoft\WindowsApps` y verificando >= 3.10) -> `python` -> `py -3`.

2. **Ruta canónica unificada de datos (`common.py`, sin split-brain):**
   - `agy` inyecta `PLUGIN_DATA` solo en hooks y MCP, no en CLIs manuales, `statusLine` ni invocaciones directas. `common.get_data_dir()` converge en una única ruta canónica: usa `BETTER_AGY_DATA_DIR` si existe; si `PLUGIN_DATA` está definida, la usa y registra un puntero `plugin_data_dir` en el caché OS (`%LOCALAPPDATA%/better-agy` en Windows o `$XDG_CACHE_HOME/better-agy` / `~/.cache/better-agy` en Unix), migrando una sola vez configuraciones previas si existían; cuando `PLUGIN_DATA` no está inyectada, lee ese puntero antes de recurrir al caché OS. `pyrun.cmd` sigue el mismo orden. Ningún script escribe estado mutable en la raíz del plugin.

3. **Alineación exacta con esquemas verificados de `agy 1.5.28` y separación núcleo puro vs adaptador:**
   - Los scripts `statusline.py`, `narrator_hook.py` y `timeline_hook.py` actúan como adaptadores delgados (lectura de `stdin`, resolución de rutas e invocación de efectos laterales), delegando formateo, sanitización, clasificación de comandos y lógica de retención/árbol de snapshots a funciones puras testables en aislamiento sin requerir procesos de `agy`.
   - **`statusline.py`:** `agy` envía `"vcs": {"type": "git"}` sin `branch`. El script lee directamente `.git/HEAD` subiendo por ancestros hasta `.git` (incluyendo archivos `.git` con `gitdir:` relativo de worktrees) sin lanzar subprocesos `git`. Si falta cuota en `stdin` o caduca el TTL de 5 min, lanza de forma desacoplada una re-invocación de sí mismo (`[sys.executable, __file__, "--refresh-usage"]` con stdio `DEVNULL` y flags de desacoplamiento), la cual captura el `stdout` de `agy usage --json` y escribe `usage_cache.json` (`"schema_version": 1`) atómicamente bajo lockfile de coalescencia (30 s).
   - **`narrator_hook.py`:** `Stop` entrega `transcriptPath`, `terminationReason`, `fullyIdle` y `continuationActive`. El hook omite narración si `continuationActive` es `true` o `terminationReason` es `USER_CANCELED`/`ERROR`, lee el JSONL por tail-seek desde el EOF (`65536` bytes, con reseteo ante truncado) usando cursor de offset en `narrator_runtime.json` (`"schema_version": 1`), filtra `source == "MODEL"` y `type == "PLANNER_RESPONSE"`, soporta `content` como string o lista de bloques de texto, elimina caracteres de control, soporta Windows y WSL2 (`powershell.exe` con `Add-Type -AssemblyName System.Speech` y `[Console]::InputEncoding = [Text.Encoding]::UTF8` leyendo `stdin`), macOS (`say --`) y Linux (`spd-say --` / `espeak-ng --`), y rota `narrator.log` al superar tamaño acotado.

4. **Aislamiento completo de `timeline`, clasificador de comandos, esquema versionado y restauración en árbol:**
   - Cada repositorio objetivo usa `--git-dir` aislado en `<data_dir>/timeline/<repo-hash>/repo.git` (sin tocar `.git` del proyecto ni usar `objects/info/alternates`). Antes de cada captura reinicia el índice temporal (`index_file.unlink(missing_ok=True)` o `git read-tree --empty`) para registrar borrados; en directorios sin `.git` resuelve `.gitignore` con `--git-dir=<repo.git> --work-tree=<repo_root> ls-files --others --exclude-standard -z`. Filtra únicamente archivos regulares existentes dentro de `repo_root` sin seguir symlinks externos, excluyendo `.git/`, secretos (`.env*`, `*.pem`, `*.key`) y archivos > 5 MB.
   - **Clasificador conservador de solo lectura:** Antes de disparar captura para `run_command`, `run_checks` o `call_mcp_tool` (`apply_edits`/`run_checks`), evalúa los comandos shell con `shlex.split` contra una lista blanca estricta (`git status`, `git diff`, `git log`, `git show`, `git branch` sin args posicionales ni flags mutadores, `ls`, `dir`, `cat`, `rg`, `findstr`, `pwd`, `echo`, `which`, `where`). Rechaza `&`, `>`, `>>`, `<`, `|`, `&&`, `||`, `;`, `` ` ``, `$(`, `(`, `)`, saltos de línea, `git -c`, `--output*`, `--ext-diff`, `--textconv`, `rg --pre*` o binarios desconocidos.
   - `PreToolUse` (matcher `write_file|edit_file|run_command|apply_edits|run_checks|call_mcp_tool`, omitiendo lectura pura) captura el snapshot `#0` de forma perezosa si la sesión aún no tiene base y devuelve siempre `{"decision": "allow"}`. `PostToolUse` (mismo matcher) y `Stop` devuelven `{}` y solo registran snapshot si `git write-tree` difiere del snapshot activo (salvo `force=True`).
   - **Esquema versionado y árbol de snapshots:** `narrator_state.json`, `narrator_runtime.json`, `config.json`, `usage_cache.json`, `settings_backup.json` y cada línea de `<session-id>.jsonl` incluyen `"schema_version": 1`. Cada entrada del JSONL incluye `"id"` único (`<session_short>-<seq:04d>`) y `"parent_id"` apuntando al snapshot activo previo (`null` en `#0`).
   - Retención por sesión: preserva el snapshot `#0` anclado y rota los siguientes manteniendo un máximo de 50 snapshots por sesión y 14 días de antigüedad.
   - `restore --apply` crea primero un snapshot `pre-restore-backup` (`force=True`, anclado bajo `refs/better-agy/backups/<id>`), calcula `git diff-tree --no-renames --name-only --diff-filter=A -r -z` entre el destino y el backup para eliminar archivos rastreados posteriores dentro de `repo_root` (y podar directorios vacíos resultantes), aplica el tree destino mediante índice temporal aislado (`git read-tree` + `git checkout-index -a -f`) y actualiza la punta activa al snapshot restaurado para ramificar sin sobrescribir la rama de backup.

5. **Desacoplamiento de scopes y validación estricta sin advertencias (`docs/AGENTS.md`):**
   - `agy plugin validate --strict` emite advertencia si existe `AGENTS.md` en la raíz del plugin, mientras permite `docs/`. Por ello las convenciones y la lista cerrada de scopes de este repositorio (`manifest`, `statusline`, `commit`, `narrator`, `timeline`, `hooks`, `tests`, `docs`) viven en `docs/AGENTS.md`, manteniendo `plugin.json` y `hooks.json` en la raíz con 0 errores y 0 advertencias.
   - `skills/commit/SKILL.md` resuelve `scope` por precedencia: (1) lista cerrada en `AGENTS.md`, `docs/AGENTS.md` o `commitlint` del repo activo si existe; (2) scopes recurrentes en kebab-case inferidos desde `git log` reciente o módulos de primer nivel; (3) omitir `scope` si es transversal.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  - Cumplir `agy plugin validate --strict` con `plugin.json` v1 (`name: "better-agy"`, `author: "Marcelo Rivera"`) y `hooks.json` inmutable válido.
  - Proveer `scripts/pyrun.cmd` con terminadores `LF` (`+x`) y `.gitattributes` para portabilidad Windows/WSL2/Linux/macOS.
  - Implementar `statusline.py` + `install_statusline.py` con `stack_with_default: true`, contexto con barra + `!` (>85%), cuotas `5h`/`7d` con caché `~` (>5 min), lectura directa de `.git/HEAD`, 3 anchos responsivos, `BETTER_AGY_ASCII=1`, `BETTER_AGY_DEBUG_STDIN=1`/`--dump-stdin` y `--set-python` sobre `PLUGIN_DATA/python_path`.
  - Redactar `docs/AGENTS.md` del repo y `skills/commit/SKILL.md` con Conventional Commits v1.0.0 + Gitmoji, precedencia de scopes, reglas de seguridad, confirmación previa y prohibición de firmas IA.
  - Implementar `narrator_hook.py` (`Stop`), `narrator_toggle.py` y `skills/narrator/SKILL.md` con tail-seek sobre `transcriptPath`, sanitización <= 200 chars, cooldown de 3 s, TTS nativo desacoplado UTF-8 y `narrator.log`.
  - Implementar `timeline_hook.py` (`PreToolUse` + `PostToolUse` + `Stop`), `timeline_cli.py` (`list`, `show`, `diff`, `restore --dry-run/--apply`, `prune`) y `skills/timeline/SKILL.md` con `--git-dir` aislado en `PLUGIN_DATA`, anclaje de snapshot `#0`, filtro > 5 MB y retención 50/14d.
  - Proveer suite de pruebas TDD con `python -m pytest` usando exclusivamente biblioteca estándar.
* **Out-of-Scope Non-Goals:**
  - Parchear binarios o paquetes internos de `agy`.
  - Agregar dependencias Python de terceros, `jq` o runtime Node/npm.
  - Usar un LLM secundario para resumir texto en `narrator`.
  - Respaldar en `timeline` archivos ignorados por `.gitignore`, secretos o archivos > 5 MB.
  - Ejecutar `git push`, `--no-verify` o `--amend` sobre historial publicado desde `commit`.

## Alternatives Weighed

* **Reescribir `hooks.json` con `--set-python` vs lanzador políglota estático `scripts/pyrun.cmd`:** Reescribir `hooks.json` falla en instalaciones de solo lectura y se pierde al actualizar; se adopta `./scripts/pyrun.cmd` con lectura de `PLUGIN_DATA/python_path`.
* **Usar `python3 || python` en `hooks.json` vs lanzador previo:** `||` re-ejecuta el script si devuelve código distinto de 0; descartado.
* **Refs en `.git` del proyecto vs `--git-dir` aislado en `PLUGIN_DATA/timeline/<repo-hash>/repo.git`:** Elegido el `--git-dir` aislado sin `alternates` para garantizar cero contaminación en el `.git` del usuario.
* **Anclar snapshot `#0` en primer `PostToolUse` vs `PreToolUse` perezoso:** Elegido `PreToolUse` perezoso antes de la primera mutación para preservar el estado real previo al primer cambio.
* **Lista cerrada global de scopes vs precedencia dinámica en `skills/commit/SKILL.md`:** Elegida precedencia dinámica para no romper repositorios externos cuando `better-agy` esté instalado globalmente.

## Key Decisions & Staging for Next Steps

* Todas las objeciones de la revisión Goldfish quedaron resueltas y alineadas con los esquemas verificados de `agy` `1.5.28`.
* Siguiente paso: ejecutar el plan de implementación por fases en `docs/superpowers/plans/2026-12-10-better-agy.md` siguiendo TDD (`python -m pytest`), `writing-skills` y verificación estricta con `agy plugin validate --strict`.
