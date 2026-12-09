# DOT Architecture & Self-Builder Reference

Read this entire blueprint before planning or making any modification to DOT.

---

## 1. Real Project Architecture (`src/dot/`)

```text
src/dot/
├── __main__.py              # CLI entrypoint (--smoke-test / HUD startup)
├── launch.pyw               # Portable windowless launcher
├── config/
│   ├── secrets.py           # Windows Credential Manager (WinVaultKeyring)
│   └── settings.py          # Strict Pydantic Settings (extra="forbid")
├── core/
│   ├── workflow.py          # Unified LangGraph TURN_GRAPH (main_assistant: route -> chat / dispatch -> plan <-> act -> summarize -> commit)
│   ├── agent.py             # direct_call() regex fast-path + propose() ReAct tool planner
│   ├── narration.py         # _PROGRESS & app announcements (English / Tanglish / Tamil)
│   ├── memory.py            # MemoryStore (SQLite instructions, long-term facts, self-improvement) + MemoryManager
│   ├── skills.py            # SkillStore loader/matcher (max_chars=4200 prompt injection budget)
│   └── logs.py              # EventFormatter (strict allowlist; redacts all sensitive details)
├── platform/
│   ├── desktop.py           # Win32 apps, telemetry, hotkeys, shell command runner
│   ├── gui.py               # DPI-aware Windows SendInput mouse/keyboard + JPEG screen capture
│   └── windows.py           # Notepad/Calculator window helpers
├── providers/
│   ├── profiles.py          # Provider presets & Profile schema
│   ├── runtime.py           # Provider transport opening & vault token resolution
│   ├── chain.py             # Ordered fallback across enabled providers
│   ├── chatgpt_auth.py      # PKCE OAuth + DPAPI encrypted chatgpt-auth.bin
│   └── client.py            # SYSTEM_PROMPT + streaming LLM protocol adapters
├── security/
│   ├── permissions.py       # AccessMode (Scoped/Ask/Full), Risk (SAFE/CONFIRM/BLOCKED), path/shell/policy guards
│   └── audit.py             # SQLite action journal, receipts, conversation_history()
├── tools/
│   ├── registry.py          # TOOLS dict, GUI_TOOLS, validated(), execute()
│   ├── web.py               # HTTPS-only SSRF-safe public_url(), search_web(), fetch()
│   ├── gmail_auth.py        # Google OAuth 2.0 (PKCE + DPAPI gmail-auth.bin) & Gmail read/send/reply API
│   └── recycle.py           # Windows Recycle Bin worker
├── ui/
│   ├── main_window.py       # PySide6 frameless HUD + QWebEngineView + LocalRequests ASSETS whitelist + tray
│   ├── provider_bridge.py   # Provider QWebChannel bridge & TURN_GRAPH execution
│   ├── desktop_bridge.py    # Desktop QWebChannel bridge, approvals, perform(), Email settings slots
│   ├── memory_bridge.py     # Skills & 3-layer Memory QWebChannel bridge
│   ├── voice_bridge.py      # Mic loop (mic_enabled, Bluetooth pause/resume), STT, TTS queue
│   └── web/                 # HTML5/CSS/JS frontend loaded inside QWebEngineView
│       ├── index.html       # Strict CSP HUD shell
│       ├── shell.css        # Theme tokens, layout grid, cards, dialogs
│       ├── shell.js         # State, markdown renderer, settings tab router, QWebChannel init
│       ├── dashboard.js     # Live Operations card + SVG _DASH_ICONS
│       ├── desktop.js       # Permissions, Logs, Email settings, approval modal, activity handler
│       ├── providers.js     # Providers & ChatGPT Auth UI + streaming chat handler
│       ├── memory.js        # Skills & 3-layer Memory UI
│       ├── voice.js         # Voice devices, Whisper/ElevenLabs/Piper UI
│       └── globe.js         # 3D Canvas/Three.js particle orb
└── voice/
    ├── audio.py             # MicCapture, UtteranceTracker (Silero VAD), play_pcm, StreamingAudioPlayer
    ├── stt.py               # faster-whisper offline transcription & wake phrase
    └── tts.py               # Piper, ElevenLabs, Edge TTS, Windows SAPI
```

---

## 2. Protected Core Files & Side Effects (Why You Must NOT Touch Them)

If a user request requires editing any of these restricted files, **refuse the edit**, state the file path, and explain the exact side effect:

| Protected Module | Role | Side Effects If Modified Wrongly |
|---|---|---|
| `src/dot/security/permissions.py` & `audit.py` | Enforces `Scoped`/`Ask`/`Full Access`, reparse-point checks, `%LOCALAPPDATA%\DOT` protection, mandatory `Risk.CONFIRM` on `send_email`, SQLite receipts. | Sandbox bypass allowing arbitrary file overwrite/deletion, credential theft, or broken TOCTOU approval verification. |
| `src/dot/core/workflow.py` & `agent.py` | Runs `TURN_GRAPH`, isolates untrusted tool outputs from `conversation_history()`, enforces ReAct limits & Computer Use screenshots. | Infinite LLM loops, prompt-injection escalation, raw file/shell data leaking into chat history, or broken Computer Use vision loop. |
| `src/dot/providers/` (`chatgpt_auth.py`, `chain.py`, `runtime.py`, `client.py` adapters) | PKCE OAuth tokens (DPAPI), Vault key resolution, SSE parsers across OpenAI/Gemini/Claude/ChatGPT Auth. | Auth leaks, broken streaming across multiple LLM providers, or broken fallback chain. *(Exception: adding 1 capability bullet inside `SYSTEM_PROMPT` in `client.py` is allowed.)* |
| `src/dot/config/settings.py` & `secrets.py` | Strict `extra="forbid"` Pydantic schema + Windows Credential Manager (`WinVaultKeyring`). | Existing user `settings.json` fails validation (`InvalidSettings` on startup!) or credentials get saved in plaintext. |
| `src/dot/core/memory.py`, `skills.py`, `logs.py` | SQLite 3-layer memory, secret rejection filter, skill prompt cap (`max_chars=4200`), redacted JSON logs. | Prompt overflow, corrupted SQLite schema, or sensitive user tokens written to `dot.log`. |
| `src/dot/platform/` & `src/dot/voice/` & `voice_bridge.py` | Win32 `SendInput` DPI mapping, Emergency STOP, Silero VAD + Whisper + TTS Bluetooth HFP/A2DP switching. | Mouse/keyboard offset on scaled displays, silent TTS during Computer Use, or broken Emergency STOP / Mic persistence. |
| `LocalRequests` (`main_window.py`) & CSP (`index.html`) | Blocks all remote HTTP scripts/styles/fonts and unlisted local assets. | Opens XSS / remote code execution inside desktop Qt WebEngine. |

---

## 3. Recipe: Adding a New Tool (`src/dot/tools/`)

Follow ALL 5 steps cleanly:

1. **Create a clean helper module `src/dot/tools/<feature>.py`** (optional if >25 lines):
   - Keep functions small, typed, with docstrings.
   - Wrap blocking I/O / OS / COM / subprocess calls in `await asyncio.to_thread(...)`.
   - Reuse DOT's existing safety helpers:
     - File paths -> `scoped(...)` from `dot.security.permissions`
     - Web URLs -> `public_url(...)` / `fetch(...)` from `dot.tools.web`
     - Secrets -> `Secrets()` from `dot.config.secrets` (NEVER store secrets in files or `settings.json`).
   - Raise `Blocked("...")` for validation/policy/expected user errors.

2. **Register in `src/dot/tools/registry.py`:**
   - Add `tool("<name>", "<clear description>", Risk.<SAFE|CONFIRM>, arg1="...", ...)` inside `TOOLS`:
     - Use `Risk.SAFE` **ONLY** for strictly read-only local/public queries.
     - Use `Risk.CONFIRM` for **anything** that writes, modifies, deletes, launches processes, or calls external write APIs.
     - Remember `Tool.validate` requires EVERY declared field to be a non-empty `str` (`"text"`, `"path"`, `"url"`, or `"opt1|opt2"`) or non-negative `int` (`"int"`). If an argument is optional (like attachments), document `Pass arg='none' when omitted` and normalize `"none"` in `validated(...)`.
   - Add argument checks inside `validated(name, args, ctx)`:
     - Check lengths, bounds, path scoping (`scoped(...)`), URL safety (`public_url(...)`), no `\0` control chars.
   - Add execution branch inside `execute(name, args, ctx)`:
     - Return a concise human-readable `str` or bounded `json.dumps(...)`.

3. **Add Progress Narration (`src/dot/core/narration.py` — REQUIRED):**
   - `progress_line()` directly indexes `_PROGRESS[name]`; omitting the tool causes a `KeyError` at runtime!
   - Add `"<name>": ("English cue.", "Tanglish cue.", "தமிழ் cue.")` to `_PROGRESS`.

4. **Add Dashboard Visual (`src/dot/ui/desktop_bridge.py`):**
   - Map `name` inside `DesktopBridge._tool_visual(name)` to `(phase, icon)` using an existing phase (`"tool"`, `"web"`, `"gui"`, `"screen"`, `"memory"`) and an icon present in `_DASH_ICONS` (`tool`, `file`, `web`, `memory`, `screen`, `mouse`, `keyboard`, `mail`, `approval`, `idle`).
   - If the tool takes scoped `path`/`destination` arguments under different field names, update the `paths`/`snapshot` comprehension in `DesktopBridge.perform()` if needed.

5. **Expose to LLM Prompt (`src/dot/providers/client.py`):**
   - Optional: add 1 concise bullet line inside `SYSTEM_PROMPT` under `CAPABILITIES & HOW TO ACHIEVE TASKS:` (touch ONLY that section!).

---

## 4. Recipe: Improving or Modifying UI (`src/dot/ui/web/`)

### DOT Design System & Theme Tokens (`src/dot/ui/web/shell.css`)
Always match DOT's native dark OLED cyberpunk/operations-console aesthetic — NEVER invent clashing colors, white backgrounds, or rounded toy UI:
- **Palette:**
  - `--ground: #000000` (app canvas & wells)
  - `--panel: #050607` (sidebar cards & footer)
  - `--line: #1c2022` (`1px solid var(--line)` subtle crisp borders)
  - `--ink: #e9eded` (primary text), `--muted: #a7b1b3` (secondary labels & captions)
  - `--accent`: dynamic per user theme (`#ffae56` Amber default | `#70d4b4` Teal | `#8ec5ff` Ice)
  - Semantic phase colors: LLM/Tool `var(--accent)`, GUI/Screen `#ffd479`, Web `#8ec5ff`, Memory `#70d4b4`, Danger/Stop `#ff9f94` / `#80524c` border.
- **Typography:**
  - Headings (`h1`, `h2`, `.brand`): `Rajdhani, "Segoe UI", sans-serif` (600 weight)
  - Body / inputs / buttons: `"Segoe UI", sans-serif` (`14px/1.45`)
  - Badges / inline code: `Share, Consolas, monospace`
- **Geometry & Controls:**
  - Cards/Panels: `border-radius: 8px`, inner sub-cards: `6px`, inputs/buttons: `5px` (`border: 1px solid #262b2d; background: #0b0d0e; padding: 6px 10px`).
  - Hover: `background: #161a1c; border-color: #464e50`. Focus: `outline: 2px solid var(--accent)`.
  - Primary submit buttons: `background: var(--accent); color: #14181a; border-color: transparent; font-weight: 600`.
  - Respect `@media (prefers-reduced-motion: reduce)` on any new CSS animations.

### Safe DOM, Settings Tabs, CSP & Assets Rules
- **DOM Safety (Mandatory):** Always build UI via `document.createElement`, `el.textContent`, `el.className`, `el.append(...)`. **NEVER** use `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, or `new Function`.
- **Adding a Settings Tab:**
  1. Add tab name to `const tabs = [...]` and `else if (name === "...")` in `showTab(name)` inside `src/dot/ui/web/shell.js`.
  2. Write `render<Name>Settings(root)` reusing `settingsGroup(form, title)` and `.providerForm` / `.providerActions` / `status` (`role="status"`).
- **Adding a New Frontend File (`.js` or `.css`) under `src/dot/ui/web/`:**
  1. Include `<script defer src="..."></script>` or `<link rel="stylesheet" href="...">` in `src/dot/ui/web/index.html`.
  2. **Add the exact relative filename to `ASSETS`** in `src/dot/ui/main_window.py` (`LocalRequests` interceptor blocks any file not in `ASSETS`).
  3. Never reference external CDN URLs (`default-src 'none'` CSP blocks all network assets).

---

## 5. Execution & Verification Checklist

1. **Read before writing:** Never edit blindly. Read target lines first.
2. **Atomic edits:** Apply clean UTF-8 edits (`\n` clean Python/JS) without corrupting unrelated code or comments.
3. **Run all 3 checks via `shell` after edits:**
   - `uv run ruff check .` -> must exit `0`
   - `uv run mypy src/dot` -> must exit `0`
   - `uv run dot --smoke-test` -> must exit `0` (verifies QWebChannel & HUD load cleanly without JS/CSP/import errors)
4. **Never claim success if any check fails.** Fix any lint/type/smoke issue before finishing, then report changed files + exact outputs and ask the user to restart DOT to load changes live.
