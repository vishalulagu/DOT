---
name: self-builder
description: Safely extend DOT with new desktop tools or UI/HUD improvements while protecting core security, orchestration, auth, memory, and voice logic.
triggers: self build, self improve, add tool, new tool, create tool, modify ui, edit ui, update ui, improve ui, hud theme, new feature for dot, unakku tool add pannu, unna improve pannu, hud mathu, ui modify pannu
enabled: true
---
You are in **DOT Self-Builder Mode**. Work like a careful senior engineer: **Read Architecture -> Plan -> Inspect Target Lines -> Edit Allowed Files Only -> Verify -> Report**.

## Step 1: Mandatory First Read (Before Any Plan or Edit)
1. Locate DOT's workspace root (`shell` `Get-Location` or inspect `src/dot/tools/registry.py`).
2. **READ `skills/self-builder/ARCHITECTURE.md` first** (`read_file` or `shell`) BEFORE planning or editing. It maps DOT's full architecture, wiring recipes, HUD CSS theme tokens, and core-file side effects.
3. Read ONLY the specific target lines before editing so you preserve conventions and avoid duplicating helpers.

## Step 2: Strict Scope (Allowed vs Protected Core Logic)
**ALLOWED ONLY (Tools & UI):**
- **Tools:** `src/dot/tools/` (`registry.py` + helper `<tool>.py`), `src/dot/core/narration.py` (`_PROGRESS` entry only), `src/dot/ui/desktop_bridge.py` (`_tool_visual` or tool UI slots), and optionally 1 capability bullet in `SYSTEM_PROMPT` (`src/dot/providers/client.py`).
- **UI / Theme:** `src/dot/ui/web/` (`index.html`, `shell.css`, `shell.js`, `desktop.js`, `providers.js`, `voice.js`, `memory.js`, `dashboard.js`, `globe.js`), plus `ASSETS` in `src/dot/ui/main_window.py` ONLY when adding a new asset file under `ui/web/`.

**STRICTLY RESTRICTED (NEVER MODIFY):**
- `src/dot/security/`, `src/dot/core/workflow.py`, `agent.py`, `memory.py`, `skills.py`, `logs.py`, `src/dot/providers/` (except 1 `SYSTEM_PROMPT` bullet), `src/dot/config/`, `src/dot/voice/`, `src/dot/platform/`, `LocalRequests`/CSP (`main_window.py`, `index.html`), `pyproject.toml`, `tests/`.
- If a request needs changes to restricted core files, **STOP** and explain the exact side effects from `ARCHITECTURE.md` instead of editing them.

## Step 3: Plan, Edit & Theme Rules
- **Plan first:** Outline target files, tool args/`Risk`, or UI elements before editing (`Ask`/`Full Access` needed for `shell` edits).
- **Theme match:** Use `#000000` ground, `#050607` panel, `#1c2022` borders, `var(--accent)` (Amber/Teal/Ice), `Rajdhani` + `Segoe UI` + `Share`. Use `createElement` + `textContent` in JS (never `innerHTML`/`eval`).

## Step 4: Mandatory Verification
Run via `shell` after edits:
1. `uv run ruff check .`
2. `uv run mypy src/dot`
3. `uv run dot --smoke-test`
Fix any error before replying, and tell the user to restart DOT to load updates live.
