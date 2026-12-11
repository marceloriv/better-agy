# Calidad: detalle de referencia

Detalle de referencia movido desde `AGENTS.md` para que ese archivo quepa en el límite de 24.000 bytes de agy.

## §7 · Qué cobertura se mide

**Qué cobertura se mide** — el número solo significa algo si se dice de qué tipo es:

| Tipo | Qué garantiza | Cuándo exigirla |
| --- | --- | --- |
| Línea | la línea se ejecutó | piso mínimo; una línea ejecutada puede seguir estando mal |
| Rama (*branch*) | cada rama de cada condicional se tomó en ambos sentidos | default recomendado para lógica con `if`/`switch` |
| Mutación | el test **falla** si se altera la lógica | solo en el núcleo crítico (dinero, permisos, cálculo); es cara, no se aplica al repo entero |

Cobertura alta con asserts débiles es cobertura falsa: un test que ejecuta código sin afirmar nada sube el porcentaje y no detecta nada. Si el umbral se persigue a costa de asserts triviales, el umbral está haciendo daño.

## §8 · Ciclomática vs cognitiva y escala de `radon cc`

**Ciclomática vs cognitiva — no son la misma métrica y no se sustituyen:** la ciclomática cuenta caminos de ejecución (predice cuántos tests hacen falta); la cognitiva, propuesta por SonarSource, mide cuán difícil es de *entender* para una persona: penaliza el anidamiento y no castiga estructuras que se leen de corrido (un `switch` plano suma poco, tres `if` anidados suman mucho). Un `switch` de 12 casos dispara la ciclomática y es trivial de leer; un método con 3 niveles de anidamiento puede tener ciclomática baja y ser ilegible. Si solo se mide una, se optimiza la métrica equivocada.

**Escala de `radon cc`** (Python), útil como referencia aunque el stack sea otro: A = 1-5, B = 6-10, C = 11-20, D = 21-30, E = 31-40, F = 41+. Objetivo práctico: **B o mejor en código nuevo**, C o peor entra a revisión explícita, no a merge silencioso.


## §15 · Qué regla se refuerza dónde

**Qué regla se refuerza dónde** — texto, hook local y CI cubren cosas distintas; el hook es rápido pero salteable (`--no-verify`), la CI es la que realmente bloquea:

| Regla | Hook local (pre-commit) | CI (bloqueante) | Solo texto |
| --- | --- | --- | --- |
| Secretos (§10) | escaneo de secretos antes del commit | repetido en CI: el hook se puede saltear | — |
| Formato y linter (§5, §8) | formateo automático | linter en verde obligatorio | — |
| Mensaje de commit (§11) | `commitlint` en `commit-msg` | validación del rango de la PR | — |
| Cobertura (§7) | — (lento para cada commit) | umbral mínimo como gate | — |
| Ramas y protecciones (§11.3) | — | branch protection del remoto | — |
| Criterio de diseño, límites del agente (§6, §12) | — | — | sí: no son automatizables |

## §7 · Pirámide de pruebas

**Qué se prueba primero**: la pirámide sigue vigente — muchos tests unitarios rápidos, menos de integración, pocos end-to-end. Invertirla (mayoría E2E) produce una suite lenta y frágil que el equipo termina ignorando.

## §7 · Proceso formal de pruebas

Proceso formal de pruebas según ISO/IEC/IEEE 29119 o IEEE 730 (plan documentado, registro de ejecución y de defectos): (no aplica: el proyecto no declara cumplimiento de esas normas). La cobertura de arriba es métrica; 29119 es proceso, no se reemplazan — si el proyecto pasa a declararlas, documentar el proceso en una sección de normativa nueva.

## §9 · CVSS, plazos de corrección y atributos de calidad

La columna CVSS aplica solo a vulnerabilidades: un bug funcional grave puede ser Crítico sin tener puntaje CVSS. Escala completa de CVSS v4.0: None 0.0, Low 0.1–3.9, Medium 4.0–6.9, High 7.0–8.9, Critical 9.0–10.0 — no reinventar bandas propias cuando la herramienta de escaneo ya entrega esta.

Plazo de corrección por severidad: Crítico inmediato (antes de cualquier nuevo release o tag), Mayor antes del próximo release, Menor backlog priorizado. Una excepción documentada necesita dueño y fecha de vencimiento, no solo justificación.

Atributos de calidad según ISO/IEC 25010 como criterios de aceptación: (no aplica: el proyecto no declara esa norma; el checklist de arriba es el criterio de aceptación vigente).

## §14 · Monorepo: regla de precedencia

Si en el futuro se añaden subproyectos independientes, rige la regla de precedencia de la especificación — *nearest file wins*, no una convención de equipo: el agente sube por el árbol de directorios desde el archivo que está editando y usa el primer `AGENTS.md` que encuentra. Consecuencias prácticas:

- Un `AGENTS.md` en un subproyecto **reemplaza** al raíz para los archivos de esa carpeta; no se fusionan automáticamente. Si una regla del raíz debe seguir valiendo ahí, repetirla o referenciarla explícitamente en el archivo hijo.
- Poner en el hijo solo lo que difiere (comandos, stack, estilo del paquete). Duplicar el raíz completo garantiza que las dos copias diverjan.
- Una instrucción directa del usuario en la conversación pesa más que cualquiera de los dos archivos.

## §16 · Windows, huella de contexto y normativa

- **Nota para Windows**: Crear symlinks requiere modo desarrollador (*Developer Mode*) o consola elevada con privilegios de administrador. Como alternativa libre de permisos especiales, usar hardlinks (`mklink /H CLAUDE.md AGENTS.md`) o un script de sincronización en hook de pre-commit.

**Optimización de huella de contexto y tokens:** (no aplica: este archivo no incluye una sección de normativas separada; si se agrega una, puede desacoplarse a un archivo dedicado como `docs/compliance/NORMATIVA.md`, dejando acá solo los punteros y las reglas operativas inmediatas).

Normativa (ISO/IEC 25010, 27001, 29119 o datos personales): (no aplica: el proyecto no declara ninguna hoy). Si cambia el alcance del proyecto (empieza a tratar datos personales, pasa a ser sistema público, se certifica), revisar ese alcance en esa misma pasada de mantenimiento — no al momento de la auditoría.
