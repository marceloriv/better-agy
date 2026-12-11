# Git Flow: detalle de referencia

Detalle de referencia movido desde `AGENTS.md` para que ese archivo quepa en el límite de 24.000 bytes de agy.

## §11.3 · Diagrama de ramas

```text
support/1.x ●───────────────────────────────●  (patch a release vieja, no muere)
             \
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

## §11.3 · Flujos Feature, Release y Hotfix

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
# (Sin branch protection remota o con bypass administrativo local):
# git checkout main && git merge --no-ff release/1.2.0 && git tag -a v1.2.0 -m "v1.2.0"
# git checkout develop && git merge --no-ff release/1.2.0 && git branch -d release/1.2.0 && git push origin main develop --tags
```

**Hotfix** (bug crítico en producción, no puede esperar al próximo release):

```bash
git checkout -b hotfix/descripcion-corta main
# fix + commit(s), version bump de patch en plugin.json
git push -u origin hotfix/descripcion-corta
# Con branch protection (GitHub/GitLab):
# 1. PR de hotfix a main -> review, CI verde, merge (--no-ff) y tag v1.2.1 en main
# 2. PR de hotfix a develop (o a release/* si hay una abierta) -> merge (--no-ff)
# 3. Limpieza tras ambos merges:
git checkout develop
git pull origin develop
git branch -d hotfix/descripcion-corta
# (Sin branch protection remota o con bypass administrativo local):
# git checkout main && git merge --no-ff hotfix/descripcion-corta && git tag -a v1.2.1 -m "v1.2.1"
# git checkout develop && git merge --no-ff hotfix/descripcion-corta && git branch -d hotfix/descripcion-corta && git push origin main develop --tags
```

**Caso concurrente (hotfix mientras hay release abierta):** el hotfix mergea a `main` y se taguea igual, pero el segundo merge va a `release/*` en vez de a `develop` (vía PR si hay branch protection) — la release ya tiene el fix cuando eventualmente mergee a `develop`. Nunca mergear el mismo hotfix dos veces a `develop`.

## §11.3 · CLI, limpieza, variante lite y advertencia de Driessen

**CLI `git-flow` (opcional):** si el equipo prefiere no memorizar los comandos de arriba, la extensión `git-flow` (nvie/AVH) los envuelve 1:1 — `git flow feature start/finish`, `git flow release start/finish`, `git flow hotfix start/finish`. Equivalente funcional, no un modelo distinto; no instalarla si nadie del equipo la va a usar, los comandos crudos de arriba alcanzan.

**Limpieza:** rama de soporte mergeada se borra local y remota en el mismo flujo de finish (comandos de arriba ya lo hacen) — no dejar `feature/*` viejas acumulándose tras el merge.

Variante lite (solo `main`+`develop`+`feature/*`+`hotfix/*`, sin `release/*` ni `support/*`): (no aplica: `better-agy` usa Git Flow con `release/*` y versionado explícito en `plugin.json`; solo se omite `support/*`).

**Antes de adoptar este modelo, leer la advertencia del propio autor.** En 2020 Driessen agregó una nota de reflexión al artículo original: el modelo se volvió dogma pese a haber sido escrito para un contexto distinto. Su criterio:

| Contexto del proyecto | Qué recomienda |
| --- | --- |
| Software con versionado explícito, varias versiones vivas en producción a la vez (desktop, librerías, on-premise, clientes en versiones distintas) | Git Flow sigue siendo adecuado |
| Aplicación web con entrega continua, una sola versión en producción, sin necesidad de soportar versiones viejas | un flujo mucho más simple, tipo **GitHub Flow** (`main` + ramas de feature de vida corta) |

"No hay panaceas": elegir con el contexto propio a la vista. Si este proyecto fuera una web con deploy continuo y aun así se copiara Git Flow completo, el resultado serían `release/*` ceremoniales que no aportan nada y dos ramas permanentes que hay que sincronizar a mano. Decisión de `better-agy`: es un plugin instalado localmente por cada usuario, con versión explícita en `plugin.json` y releases tagueados, no una web con deploy continuo; por eso se mantiene Git Flow (sin `support/*`).

## §11.3 · Ramas permanentes, ramas de soporte y `support/*`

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
| `support/*` | tag de una versión `main` vieja | solo a sí misma (parches de esa línea vieja); a `develop` únicamente vía cherry-pick si el fix aplica también a la línea actual | `support/1.x` | mientras esa versión mayor siga en soporte |

`support/*` — (no aplica: sin releases legacy en paralelo; `better-agy` mantiene una sola línea de versión). Es el tipo de rama menos estandarizado incluso en la herramienta `git-flow` original — si en el futuro se sostienen releases mayores en paralelo, se documentará acá el criterio propio para abrir una antes de crearla, sin asumir default.
