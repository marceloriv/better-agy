# AGENTS.md

`AGENTS.md` es un formato abierto: un Markdown en la raíz del repositorio que los agentes de código leen antes de actuar. Se formalizó como especificación abierta en agosto de 2025 (impulsada por OpenAI con Google, Cursor y Factory) y hoy la mantiene la Agentic AI Foundation, bajo la Linux Foundation. Lo leen de forma nativa Codex, Cursor, Copilot, Gemini CLI, Aider, Windsurf, Zed y otras herramientas — por eso conviene mantener **un** archivo y symlinkear los formatos propietarios hacia él (§16), en vez de sostener copias que divergen.

La especificación no impone secciones: define el lugar y la regla de precedencia (§14). Todo lo que sigue es la convención de este equipo, no el estándar. En `better-agy` este documento vive en `docs/AGENTS.md` como referencia de convenciones del repositorio.

## 0. Jerarquía de reglas

Cuando dos reglas de este archivo entran en conflicto, se resuelven en este orden:

1. Seguridad y corrección — nunca se sacrifican por ninguna otra regla.
2. Convenciones del proyecto (stack, estilo, arquitectura) — se siguen salvo instrucción explícita en contrario.
3. Minimalismo (sección 6, disciplina Ponytail) — se aplica solo después de satisfacer 1 y 2.

## 1. Resumen del proyecto

`better-agy` es un plugin para Antigravity CLI que provee una statusline adaptativa, flujo de commits con Conventional Commits y Gitmoji, narrador al cierre de turno y snapshots aislados de línea de tiempo en git. Lo utilizan desarrolladores que operan Antigravity CLI en Windows, macOS y Linux.

## 2. Stack técnico

- Lenguaje: Python 3.10+ (solo librería estándar en runtime; sin dependencias externas en `scripts/`).
- Framework: (no aplica: plugin nativo de Antigravity CLI ejecutado mediante `hooks.json` y `scripts/pyrun.cmd`; pruebas con `pytest` 9.x).
- Gestor de paquetes: `pip` / entorno Python del sistema para desarrollo (`pytest`).

## 3. Estructura del proyecto

```text
scripts/    # lanzador políglota pyrun.cmd y scripts Python del plugin
tests/      # suite de pruebas pytest con estructura espejo
docs/       # documentación y convenciones del repositorio
```

## 4. Comandos

```bash
# instalar dependencia de desarrollo para pruebas
python -m pip install pytest
# validar manifiesto y hooks del plugin con Antigravity CLI
agy plugin validate --strict .
# test completo (uso explícito, no por defecto en cada cambio)
python -m pytest
# test acotado a un archivo (preferir este en el día a día)
python -m pytest tests/test_manifest.py -v
# levantar entorno local: (no aplica: los hooks y scripts se invocan directamente desde Antigravity CLI o pytest)
```

## 5. Estilo de código

Regla: Python 3.10+ usando únicamente librería estándar en `scripts/`, funciones pequeñas y puras cuando sea posible, validación explícita de entradas y rutas POSIX (`/`) en manifiestos y hooks.

```python
from pathlib import Path


def resolve_data_dir(env_value: str | None, fallback: Path) -> Path:
    if env_value:
        return Path(env_value)
    return fallback
```

Código legacy con patrón distinto: (no aplica: repositorio inicializado desde cero sin código legacy).

## 6. Disciplina anti-sobreingeniería (Ponytail)

Escalera de decisión antes de escribir código nuevo:

1. ¿Es necesario construir esto? (YAGNI)
2. ¿La librería estándar ya lo resuelve? Úsala.
3. ¿Una función nativa de la plataforma lo cubre? Úsala.
4. ¿Una dependencia ya instalada lo resuelve? Úsala.
5. ¿Se puede resolver en una línea? Hazlo en una línea.
6. Solo entonces: escribe el mínimo código funcional.

No aplicar pereza en: comprensión completa del problema, validación de inputs en fronteras de confianza, manejo de errores que previene pérdida de datos, seguridad, accesibilidad, calibración de hardware real, y cualquier cosa explícitamente solicitada.

Toda lógica no trivial deja una verificación ejecutable mínima (assert o test pequeño) — salvo que la sección 7 exija más: ese umbral es convención de proyecto (jerarquía §0, nivel 2) y prevalece sobre este mínimo.

Niveles: lite / full (defecto) / ultra.

## 7. Pruebas

Cobertura mínima: 80% en funciones nuevas. Cubrir camino feliz, camino de error, casos límite.

**Qué cobertura se mide** — el número solo significa algo si se dice de qué tipo es:

| Tipo | Qué garantiza | Cuándo exigirla |
| --- | --- | --- |
| Línea | la línea se ejecutó | piso mínimo; una línea ejecutada puede seguir estando mal |
| Rama (*branch*) | cada rama de cada condicional se tomó en ambos sentidos | default recomendado para lógica con `if`/`switch` |
| Mutación | el test **falla** si se altera la lógica | solo en el núcleo crítico (dinero, permisos, cálculo); es cara, no se aplica al repo entero |

Cobertura alta con asserts débiles es cobertura falsa: un test que ejecuta código sin afirmar nada sube el porcentaje y no detecta nada. Si el umbral se persigue a costa de asserts triviales, el umbral está haciendo daño.

**Qué se prueba primero**: la pirámide sigue vigente — muchos tests unitarios rápidos, menos de integración, pocos end-to-end. Invertirla (mayoría E2E) produce una suite lenta y frágil que el equipo termina ignorando.

**Tests inestables (*flaky*)**: un test que falla de forma intermitente es un test roto, no ruido. Política: arreglo inmediato — nunca "correr de nuevo hasta que pase", eso entrena al equipo a ignorar el rojo.

Framework: `pytest`. Ubicación: `tests/` con estructura espejo del código fuente.

Técnica de diseño de casos declarada por caso no trivial (partición de equivalencia, valores límite, tabla de decisión).

```python
import json
from pathlib import Path


def test_plugin_name_is_better_agy():
    data = json.loads(Path("plugin.json").read_text(encoding="utf-8"))
    assert data["name"] == "better-agy"
```

## 8. Métricas de claridad

Umbrales de referencia (McCabe / práctica de industria):

| Métrica | Umbral | Cómo medir |
| --- | --- | --- |
| Complejidad ciclomática | ≤ 10 por función (hasta 15 en código no crítico) | `radon cc` / revisión manual |
| Complejidad cognitiva | ≤ 15 por función | SonarLint / revisión manual |
| Longitud de función | ≤ 40 líneas | linter / revisión manual |
| Nesting | ≤ 3 niveles | revisión manual |
| Docstrings/JSDoc | obligatorio en funciones públicas | revisión en PR |

**Ciclomática vs cognitiva — no son la misma métrica y no se sustituyen:** la ciclomática cuenta caminos de ejecución (predice cuántos tests hacen falta); la cognitiva, propuesta por SonarSource, mide cuán difícil es de *entender* para una persona: penaliza el anidamiento y no castiga estructuras que se leen de corrido (un `switch` plano suma poco, tres `if` anidados suman mucho). Un `switch` de 12 casos dispara la ciclomática y es trivial de leer; un método con 3 niveles de anidamiento puede tener ciclomática baja y ser ilegible. Si solo se mide una, se optimiza la métrica equivocada.

**Escala de `radon cc`** (Python), útil como referencia aunque el stack sea otro: A = 1-5, B = 6-10, C = 11-20, D = 21-30, E = 31-40, F = 41+. Objetivo práctico: **B o mejor en código nuevo**, C o peor entra a revisión explícita, no a merge silencioso.

## 9. Procedimientos QA

Checklist pre-entrega: tests en verde, linter limpio, type checking sin errores, sin secrets hardcodeados, sin SQL injection (no aplica: sin base de datos relacional), documentación actualizada.

| Severidad | Acción | Equivalente CVSS v4.0 (si el hallazgo es de seguridad) |
| --- | --- | --- |
| Crítico | bloquea el merge | Critical 9.0–10.0 / High 7.0–8.9 |
| Mayor | corregir antes del merge salvo excepción documentada | Medium 4.0–6.9 |
| Menor | issue de seguimiento post-merge | Low 0.1–3.9 |

La columna CVSS aplica solo a vulnerabilidades: un bug funcional grave puede ser Crítico sin tener puntaje CVSS. Escala completa de CVSS v4.0: None 0.0, Low 0.1–3.9, Medium 4.0–6.9, High 7.0–8.9, Critical 9.0–10.0 — no reinventar bandas propias cuando la herramienta de escaneo ya entrega esta.

Plazo de corrección por severidad: Crítico inmediato, Mayor antes del próximo release, Menor backlog priorizado. Una excepción documentada necesita dueño y fecha de vencimiento, no solo justificación.

## 10. Seguridad

Nunca commitear secretos, tokens o credenciales. Validar inputs en toda frontera de confianza. No introducir dependencias sin revisión.

Dónde viven los secretos reales: (no aplica: `better-agy` no almacena ni gestiona secretos propios; cualquier credencial o configuración del usuario permanece en su entorno local fuera del repositorio).

## 11. Commits y PR

Conventional Commits v1.0.0 (spec estricta, sin desviaciones). Formato:

```text
<tipo>(<alcance>)?(!)?: <sujeto>
<línea en blanco>
<cuerpo>
<línea en blanco>
<footer>
```

PR debe indicar qué cambia y por qué, no solo qué archivos.

### 11.0 Reglas de la spec (MUST, no negociables)

Directo de conventionalcommits.org v1.0.0 — violar cualquiera de estas invalida el commit como Conventional Commit, no es cuestión de estilo:

- Header: `tipo` + alcance opcional entre paréntesis + `!` opcional + `:` + espacio único + sujeto. Sin espacio antes de los dos puntos, sujeto arranca justo tras `:`.
- `feat` únicamente para funcionalidad nueva (MINOR en semver). `fix` únicamente para corrección de bug (PATCH en semver).
- Cuerpo, si existe, separado del header por exactamente una línea en blanco.
- Footer, si existe, separado del cuerpo por una línea en blanco. Formato git trailer: `Token: valor` o `Token #valor`. El token usa guiones en vez de espacios (`Reviewed-by`, `Refs`, no "Reviewed by"). El valor de un footer puede extenderse en varias líneas hasta que aparece el siguiente token válido.
- Breaking change — dos formas, no excluyentes, con una alcanza:
  1. Footer `BREAKING CHANGE: <descripción>` (el token va siempre en mayúsculas — única unidad de la spec que es case-sensitive; `BREAKING-CHANGE` es sinónimo válido de `BREAKING CHANGE`).
  2. `!` inmediatamente antes de los dos puntos del header: `feat(scope)!: ...`.
  Un breaking change en cualquier tipo (no solo `feat`/`fix`) fuerza MAJOR en semver.
- `revert`: sujeto describe el commit revertido; footer obligatorio `This reverts commit <hash-completo>.`
- Tipos fuera de `feat`/`fix`/breaking (`docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`) son permitidos por la spec pero no aportan bump de semver por sí solos.

### 11.1 Reglas del proyecto

- Idioma: sujeto/cuerpo/footer en español. Tipo siempre en inglés (estándar commitlint config-conventional).
- Sujeto: imperativo presente, minúsculas, sin punto final, ≤72 chars (ideal ≤50). Detalle en el cuerpo, nunca en el sujeto.
- Alcance opcional, kebab-case, lista cerrada del área tocada: `manifest`, `statusline`, `commit`, `narrator`, `timeline`, `hooks`, `tests`, `docs` — agregar alcance nuevo a la lista si el área es real y recurrente, no inventar uno de un solo uso; omitir si el cambio es transversal.
- Cuerpo: qué y por qué, nunca cómo (el diff ya dice cómo). Un commit = un cambio lógico.
- Footer: `Closes #N`/`Fixes #N` para issues; breaking change siempre documentado en footer aunque ya lleve `!` en el header.
- Enforcement mecánico (opcional, recomendado): `commitlint` + hook de `husky`/`lefthook` en `commit-msg` — actualmente no instalado en el repositorio; los agentes y contribuyentes deben validar el formato manualmente antes de commitear.

Nunca agregar trailers/firmas de autoría de agente/IA a un commit ni a un PR (líneas tipo `Co-Authored-By: <agente>`, `<Agente>-Session: <url>`, "Generated with…", enlaces de sesión, o equivalentes de cualquier herramienta, no solo una en particular), salvo que el usuario lo pida explícitamente para ese commit o PR puntual. Por defecto, mensaje de commit y descripción de PR limpios, sin firma de agente, sin importar cuál se esté usando.

**Alcance ampliado (no solo commits/PR):** sin comentarios tipo "generado por IA/agente", sin headers de archivo con firma de autoría de agente, sin menciones en README/CHANGELOG/licencias, sin watermarks en código o docs generados — salvo pedido explícito del usuario puntual para ese artefacto.

### 11.2 Gitmoji

Formato con Gitmoji: `:emoji: <tipo>(<alcance>)?(!)?: <sujeto>`.

- Emoji obligatorio al inicio de todo commit, prioridad de menor a mayor:
  1. Gitmoji por defecto según tipo (gitmoji.dev), con el significado oficial de cada uno — el mapeo funciona porque coincide con la semántica del catálogo, no por convención local: `feat`→✨ (*introduce new features*), `fix`→🐛 (*fix a bug*), `docs`→📝 (*add or update documentation*), `style`→🎨 (*improve structure/format of the code*), `refactor`→♻️ (*refactor code*), `perf`→⚡️ (*improve performance*), `test`→✅ (*add, update or pass tests*), `build`→📦️ (*update compiled files or packages*), `ci`→👷 (*add or update CI build system*), `chore`→🔧 (*config/tooling change*), `revert`→⏪️ (*revert changes*).
  2. Gitmoji específico del catálogo si encaja mejor: 💥 breaking, 🎉 inicio proyecto, 🔥 quitar código, 💄 UI, 🔒 seguridad, 🚀 deploy — sin extras personalizados fuera del catálogo base de gitmoji.dev.
  3. Emoji personalizado para dominio del proyecto (ej. 🐋 al tocar Docker) — libre si el significado no es ambiguo.
- Excepción: merge commits y bots (dependabot) no se reescriben a este formato.
- No contradice la regla de firma de agente arriba: el emoji es semántico (tipo de cambio), no atribución de autoría — sigue sin ir `Co-Authored-By` ni equivalentes salvo pedido explícito.

### 11.3 Ramas (Git Flow completo — modelo Driessen)

Dos ramas permanentes + tipos de rama de soporte con vida limitada.

```
main    ●─────●───────────●───────●──────────●───►
              ▲(tag v1.0) ▲(tag v1.0.1)      ▲(tag v1.1.0)
              │  merge    │ merge             │  merge
   release/1.0.0          │        release/1.1.0
        ▲                 │             ▲
        │  merge          │hotfix/1.0.1 │  merge
develop ●──●───●───●──────●─────●───────●───●───►
           \   \   \            \       /
       feature/a  feature/b   feature/c
```

**Ramas permanentes:**

| Rama | Rol |
| --- | --- |
| `main` (o `master`) | Producción. Todo commit en `main` es, por definición, un release, siempre tagueado. Se llega solo por merge desde `release/*` o `hotfix/*`, nunca por commit directo ni merge directo de `feature/*`. |
| `develop` | Integración. Última línea de desarrollo, punto de partida de toda `feature/*`. |

**Ramas de soporte:**

| Tipo | Nace de | Mergea a | Naming | Vive hasta |
| --- | --- | --- | --- | --- |
| `feature/*` | `develop` | `develop` (vía PR) | `feature/descripcion-corta` | PR mergeado a `develop` |
| `release/*` | `develop` | `main` **y** `develop` | `release/x.y.z` | merge + tag |
| `hotfix/*` | `main` | `main` **y** `develop` (o a `release/*` si hay una abierta — ver caso concurrente abajo) | `hotfix/descripcion-corta` | merge + tag |
| `support/*` | (no aplica: sin releases legacy en paralelo) | — | — | — |

`support/*` — (no aplica: sin releases legacy en paralelo). Es el tipo de rama menos estandarizado incluso en la herramienta `git-flow` original — si en el futuro se sostienen releases mayores en paralelo, se documentará acá el criterio explícito antes de abrirla.

Versión de `release/*`/`hotfix/*` sigue semver, determinado por Conventional Commits (§11.0: `feat`→MINOR, `fix`→PATCH, breaking→MAJOR).

**Feature:**

Al terminar una feature, siempre se crea un Pull Request hacia `develop`. Nunca hacer merge directo a `develop`.

```bash
git checkout develop
git checkout -b feature/descripcion-corta
# ... trabajo, commits ...
git push -u origin feature/descripcion-corta
# Crear Pull Request hacia develop (nunca merge local directo a develop)
# Tras revisión, checks en verde y merge del PR en remoto:
git checkout develop
git pull origin develop
git branch -d feature/descripcion-corta
```

**Release** (preparar un release: freeze de features, version bump, últimos fixes menores — nada de feature nueva acá):

```bash
git checkout -b release/1.2.0 develop
# bump de versión en plugin.json y commit(s)
git push -u origin release/1.2.0
# Con branch protection (GitHub/GitLab):
# 1. PR de release/1.2.0 a main -> review, CI verde, merge (--no-ff) y tag v1.2.0 en main
# 2. PR de release/1.2.0 (o back-merge) a develop -> merge (--no-ff) para sincronizar
# 3. Limpieza tras ambos merges:
git checkout develop
git pull origin develop
git branch -d release/1.2.0
```

**Hotfix** (bug crítico en producción, no puede esperar al próximo release):

```bash
git checkout -b hotfix/descripcion-corta main
# fix + commit(s), version bump de patch
git push -u origin hotfix/descripcion-corta
# Con branch protection (GitHub/GitLab):
# 1. PR de hotfix a main -> review, CI verde, merge (--no-ff) y tag v1.2.1 en main
# 2. PR de hotfix a develop (o a release/* si hay una abierta) -> merge (--no-ff)
# 3. Limpieza tras ambos merges:
git checkout develop
git pull origin develop
git branch -d hotfix/descripcion-corta
```

**Caso concurrente (hotfix mientras hay release abierta):** el hotfix mergea a `main` y se taguea igual, pero el segundo merge va a `release/*` en vez de a `develop` (vía PR si hay branch protection) — la release ya tiene el fix cuando eventualmente mergee a `develop`. Nunca mergear el mismo hotfix dos veces a `develop`.

`--no-ff` siempre (nunca fast-forward) — conserva el commit de merge como marcador de la rama completa, necesario para revertir la feature/release/hotfix entera con un solo `git revert -m 1 <hash-del-merge>`.

**Reglas nunca:**

- Nunca merge directo de `feature/*` a `develop` — al terminar una feature, siempre se crea un Pull Request hacia `develop`, nunca merge directo.
- Nunca commit directo a `main` o `develop` — todo entra por PR o merge de rama de soporte autorizada.
- Nunca force-push a `main`, `develop`, `release/*` o `hotfix/*` una vez publicadas — son ramas compartidas.
- Nunca rebase de una rama ya pusheada que otros puedan tener checkout local (`feature/*` propia sí se puede rebasear antes de publicar).
- Nunca borrar `release/*`/`hotfix/*` sin haber mergeado a ambos destinos — si se aborta, documentarlo en el PR/issue antes de borrar.

**Branch protection / PR (si el remoto es GitHub/GitLab):** `main` y `develop` protegidas, requieren PR + al menos 1 review antes de merge, checks de CI en verde obligatorios (ver §4/§9). `release/*` y `hotfix/*` heredan la misma exigencia por ser destino de merge a `main`. `feature/*` sin restricción, es la rama de trabajo diario.

**CLI `git-flow` (opcional):** si el equipo prefiere no memorizar los comandos de arriba, la extensión `git-flow` (nvie/AVH) los envuelve 1:1 — `git flow feature start/finish`, `git flow release start/finish`, `git flow hotfix start/finish`. Equivalente funcional, no un modelo distinto; no instalarla si nadie del equipo la va a usar, los comandos crudos de arriba alcanzan.

**Limpieza:** rama de soporte mergeada se borra local y remota en el mismo flujo de finish (comandos de arriba ya lo hacen) — no dejar `feature/*` viejas acumulándose tras el merge.

**Nota sobre el modelo:** `better-agy` usa Git Flow con versionado explícito en `plugin.json` (sin `support/*` al no mantener releases legacy en paralelo).

## 12. Límites del agente

**Siempre** (sin pedir permiso): editar código, tests, docs dentro del repo; crear commits locales; crear, cambiar y borrar ramas locales de trabajo (`feature/*`).

**Preguntar primero**: force-push, `git reset --hard`/`clean`, agregar o actualizar dependencias, cualquier acción que afecte estado compartido (push, PR, deploy a staging).

**Nunca sin aprobación explícita**:

- Migraciones de base de datos aplicadas.
- Configuración de CI/CD.
- Archivos de secretos o `.env`.
- Deploy a producción (ver sección 13).
- Merge directo de ramas `feature/*` a `develop` (siempre crear Pull Request hacia `develop`, nunca merge directo).
- Comandos que listen o vuelquen variables de entorno completas en terminal/logs (`env`, `printenv`, `Get-ChildItem env:`) para prevenir filtración accidental de secretos.
- Reescritura de historial publicado (`rebase`, `amend`, `filter-branch` sobre commits ya pusheados).
- Borrado de datos o de infraestructura: `DROP`, `TRUNCATE`, `DELETE` sin `WHERE`, `terraform destroy`, borrado de buckets o de volúmenes.
- Comunicación hacia afuera del repositorio: comentar en un issue/PR de terceros, enviar correo, publicar en un canal, abrir un ticket en un sistema externo.

El criterio de fondo, no la lista: **lo reversible dentro del repo se hace; lo que sale del repo, borra datos o reescribe historial compartido se pregunta.** Una aprobación vale para la acción concreta que se aprobó, no para las siguientes del mismo tipo. Ante duda genuina sobre en qué categoría cae algo, se pregunta — el costo de preguntar es un mensaje, el de equivocarse puede ser un restore.

## 13. Deploy (opcional)

(no aplica: `better-agy` se distribuye como plugin de Antigravity CLI sin pipeline de deploy a servidor ni ambientes staging/producción).

## 14. Monorepo (opcional)

(no aplica: repositorio único para el plugin `better-agy`; la regla *nearest file wins* de la especificación `AGENTS.md` aplica si en el futuro se añaden subproyectos independientes).

## 15. Enforcement

Este archivo es orientativo, no mecánicamente forzado — un agente puede omitir *aplicar* una regla si la juzga innecesaria para el cambio puntual, pero eso no autoriza *borrar o resumir* el texto de la regla en el archivo mismo. Las reglas críticas (secretos, cobertura mínima, linter) deben reforzarse además con pre-commit hooks y CI, no depender solo de este texto.

**Qué regla se refuerza dónde** — texto, hook local y CI cubren cosas distintas; el hook es rápido pero salteable (`--no-verify`), la CI es la que realmente bloquea:

| Regla | Hook local (pre-commit) | CI (bloqueante) | Solo texto |
| --- | --- | --- | --- |
| Secretos (§10) | escaneo de secretos antes del commit | repetido en CI: el hook se puede saltear | — |
| Formato y linter (§5, §8) | formateo automático | linter en verde obligatorio | — |
| Mensaje de commit (§11) | `commitlint` en `commit-msg` | validación del rango de la PR | — |
| Cobertura (§7) | — (lento para cada commit) | umbral mínimo como gate | — |
| Ramas y protecciones (§11.3) | — | branch protection del remoto | — |
| Criterio de diseño, límites del agente (§6, §12) | — | — | sí: no son automatizables |

Regla de dedo: si algo importa y **puede** verificarse mecánicamente, no dejarlo solo escrito acá. Si no puede, escribirlo con el porqué — es lo único que lo sostiene.

## 16. Mantenimiento

Tratar como código. Empezar corto (secciones opcionales fuera hasta que hagan falta), añadir una sección cuando el agente falle repetidamente en algo concreto, eliminar una sección cuando la convención cambie. Revisar cada sprint o, en equipos chicos, trimestral.

Si otra herramienta requiere su propio archivo de reglas (`CLAUDE.md`, `.cursorrules`), symlinkearlo a este en vez de duplicar contenido — una sola fuente de verdad.

- **Nota para Windows**: Crear symlinks requiere modo desarrollador (*Developer Mode*) o consola elevada con privilegios de administrador. Como alternativa libre de permisos especiales, usar hardlinks (`mklink /H CLAUDE.md docs\AGENTS.md`) o un script de sincronización en hook de pre-commit.
