---
name: commit
description: Use when preparing, staging, formatting, or reviewing git commits in a repository, especially under urgency or when unstaged changes or sensitive files exist.
---

# Commit Workflow

**Violating the letter of staging, formatting, or confirmation rules under urgency violates the spirit of safe git history.**

## Gate 1: Inspect Workspace and History

Run these commands before proposing or staging anything:

```bash
git diff --staged
git status --short
git log -n 10 --oneline
```

1. **Secrets and artifacts guard:** If `git status --short` shows `.env*`, `*.pem`, `*.key`, credentials, `node_modules/`, `__pycache__/`, or `.venv/`, STOP and warn the user. Never stage sensitive files or build artifacts.
2. **History conventions:** Inspect the last 10 commits in `git log` for:
   - **Gitmoji style:** Use `:shortcode:` (for example `:sparkles:`) only if the majority of the last 10 commits uses shortcodes; otherwise use Unicode emoji.
   - **Subject language:** Default to Spanish; match another language only if the majority of the last 10 commits uses it consistently.
3. **Skip non-conventional commits:** Never rewrite merge commits or automated bot commits.

## Gate 2: Group and Confirm Staging

If `git diff --staged` is empty:

1. Group unstaged and untracked safe files by logical intent (one commit equals one logical change).
2. Present the proposed file group to the user.
3. **WAIT for explicit user approval before running `git add`.**

Never run `git add` speculatively when the staging area is empty.

## Gate 3: Resolve Scope Dynamically

Determine `<alcance>` using this strict precedence order (never hardcode another repository's closed scope list):

1. Check the active repository's `AGENTS.md`, `docs/AGENTS.md`, or `commitlint` configuration (`commitlint.config.*`, `.commitlintrc*`) for a declared scope list.
2. Otherwise infer recurring kebab-case scopes from recent `git log` headers or top-level modules.
3. Omit `<alcance>` when the change is cross-cutting.

## Gate 4: Format Header, Gitmoji, Body, and Footers

Required format (Conventional Commits v1.0.0 + mandatory Gitmoji):

```text
<emoji> <tipo>(<alcance>)?(!)?: <sujeto>

<cuerpo>

<footer(s)>
```

### Gitmoji Selection Priority

1. **Specific catalog Gitmoji** when it matches the change more precisely:

| Gitmoji | Meaning |
|---------|---------|
| 💥 | Breaking change |
| 🎉 | Initial commit or project start |
| 🔥 | Delete code or files |
| 💄 | UI or statusline styling |
| 🔒 | Security fix |
| 🚀 | Release or deploy |

2. **Default Gitmoji by `<tipo>`**:

| Type | Emoji | Meaning |
|------|-------|---------|
| `feat` | ✨ | New feature |
| `fix` | 🐛 | Bug fix |
| `docs` | 📝 | Documentation |
| `style` | 🎨 | Code structure or formatting |
| `refactor` | ♻️ | Code refactor |
| `perf` | ⚡️ | Performance improvement |
| `test` | ✅ | Add or update tests |
| `build` | 📦️ | Build system or dependencies |
| `ci` | 👷 | CI configuration |
| `chore` | 🔧 | Tooling or maintenance |
| `revert` | ⏪️ | Revert previous commit |

3. **Unambiguous domain emoji** only when neither (1) nor (2) fits (for example `🐋` for Docker).

### Strict Spec Rules

- **`<tipo>`:** Always lowercase English (`feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`).
- **Separators:** Zero spaces before `:`, single space after `:`.
- **`<sujeto>`:** Spanish default (or majority language of last 10 commits), imperative present, lowercase, no trailing period, `<= 72` characters (ideal `<= 50`).
- **Body:** Separated from header by one blank line; explain *what* changed and *why*, never *how*.
- **Footers:** Separated from body by one blank line:
  - `BREAKING CHANGE: <description>` is mandatory on any breaking change, even when `!` is already present in the header.
  - `This reverts commit <full-sha>.` is mandatory on `revert` commits.
  - `Closes #N` or `Fixes #N` for issue links.

Example breaking commit:

```text
💥 feat(api)!: exigir token firmado en endpoints privados

Reemplaza la validación opcional por verificación estricta para evitar acceso anónimo.

BREAKING CHANGE: las peticiones sin cabecera Authorization ahora devuelven 401.
```

## Gate 5: Confirm Commit and Hard Prohibitions

Before running `git commit`:

1. Show the exact staged/affected file list and the full proposed commit message.
2. **WAIT for explicit user approval.**

### Hard Prohibitions (No Exceptions)

- Never run `git commit --no-verify`.
- Never run `git commit --amend` on published history.
- Never run `git push` unless the user explicitly asked to push.
- Never add `Co-Authored-By`, `<Agent>-Session`, session URLs, or "Generated with..." watermarks.

## Rationalization Table

| Excuse | Reality |
|--------|---------|
| "User wants it fast, skip staging preview" | Staging unreviewed files risks committing `.env` or unrelated edits. Propose groups and wait. |
| "Already used `!`, no need for footer" | `BREAKING CHANGE:` footer is mandatory alongside `!` to document migration impact. |
| "Might as well `git push` too" | `git push` modifies shared remote state. Never push without an explicit request. |
| "Hooks are slow, pass `--no-verify`" | Bypassing hooks hides broken checks. Fix the failure or report the block. |

## Red Flags - STOP

- Running `git add` before showing file groups when `git diff --staged` is empty
- Running `git commit` before the user approves the exact message and file list
- Running `git push`, `--no-verify`, or `--amend` on pushed commits
- Missing Gitmoji prefix, uppercase subject, trailing period, or English subject when repo uses Spanish
