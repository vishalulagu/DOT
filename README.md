# DOT — Native Windows Desktop Assistant

DOT is a privacy-first Windows 10/11 desktop assistant with a native PySide6 + HTML5/Canvas HUD, a voice-synchronized particle core, a live ReAct operations dashboard, multi-provider streaming chat (including **ChatGPT Auth** OAuth for ChatGPT Plus/Pro), persistent skills and 3-layer memory, local voice recognition/synthesis, permission-checked desktop tools, and optional Vision **Computer Use** (direct mouse & keyboard automation).

---

## Features

- **Native Frameless HUD & Voice-Synced Core:** Compact resting orb that expands and pulses in real time with voice amplitude, accent color themes (`Amber`, `Teal`, `Ice`), compact orb mode, always-on-top pinning, system tray support, and `F11` fullscreen.
- **Live Operations Dashboard:** Real-time animated view of what DOT is doing right now (`LLM Reasoning`, `ReAct Step`, `Web Search`, `Desktop Tool`, `Mouse / Keyboard GUI`, `Awaiting Approval`, and live **Self-Improvement Memory** updates).
- **Multi-Provider LLM & OAuth Support:**
  - **ChatGPT Auth (OAuth 2.0 PKCE + Dynamic Client Registration):** Sign in with your **ChatGPT Go / Plus / Pro / Business** account via browser (`auth.openai.com`) and run OpenAI Responses API models against your ChatGPT plan limits — tokens encrypted at rest via Windows DPAPI.
  - **API Key Providers:** OpenAI, Google Gemini, Anthropic Claude, NVIDIA NIM, OpenRouter, Groq, and **+ Custom provider** (any OpenAI-compatible HTTPS or loopback endpoint, e.g., Ollama / llama.cpp / LM Studio).
  - Automatic ordered **fallback** across enabled providers on transient network failures.
- **True Multi-Step ReAct Desktop Agent:**
  - Chains multiple reasoning and tool steps automatically (`Reason → Act → Observe → Summarize`) for complex multi-task commands.
  - Tool outputs feed back to the LLM for concise synthesis rather than flooding the conversation panel with raw logs.
- **Optional Vision Computer Use (`GUI ON/OFF`):**
  - Direct DPI-aware Windows `SendInput` mouse (`move`, `click`, `double_click`, `right_click`, `middle_click`, `scroll_up`, `scroll_down`, `drag`) and Unicode/shortcut keyboard automation paired with fast scaled JPEG screen capture (`≤1280px`).
  - Protected against clicking inside DOT's own window or elevated Windows security/credential dialogs.
- **Skills Folder & 3-Layer Persistent Memory:**
  - **Skills Folder (`SKILL.md`):** Drop reusable Markdown skills into `%LOCALAPPDATA%\DOT\skills` (or the workspace `skills/` folder), trigger automatically or via `/skill <name>`, and manage them in **Settings → Skills**.
  - **Instructions Memory:** Standing user rules (`global`, `chat`, or `tools` scope) with priority and enable/disable toggles.
  - **Long-Term Memory:** Searchable facts, preferences, project details, and people persisted in SQLite with deduplication and secret-pattern rejection.
  - **Self-Improvement Memory:** Automatically captures lessons from tool errors and user corrections, plus optional LLM reflection (**Reflect & improve now** or `auto_reflect`).
- **Offline-First Voice (English, Tamil & Tanglish):**
  - Local `faster-whisper` + Silero VAD speech recognition, continuous mic toggle, Hold-to-Talk button, global Push-to-Talk (`Ctrl+Alt+Space`), and optional `Hey DOT` wake word.
  - Multi-engine TTS: local Piper `.onnx` models, optional ElevenLabs streaming, optional Edge TTS (including Tamil neural voices), and offline Windows SAPI (`pyttsx3`) with instant barge-in interruption.
- **Permission Guardrails & Emergency STOP:**
  - Three access modes (`Scoped`, `Ask`, `Full Access`), per-tool `SAFE` / `CONFIRM` / `BLOCKED` overrides, immutable call approvals (with `send_email` / `reply_email` always requiring explicit confirmation), Recycle Bin deletion, SSRF-guarded web requests, redacted audit logs, and global **Emergency STOP** (`Ctrl+Alt+Esc`).
- **Gmail OAuth 2.0 Integration (`read_emails`, `send_email`, `reply_email`):**
  - Connect your Gmail via Google Cloud Desktop OAuth (`Sign in with Google`) under **Settings → Email** with DPAPI-encrypted local credentials/tokens (`%LOCALAPPDATA%\DOT\gmail-auth.bin`), inbox search & reading, thread replies, file attachments (up to 25 MB), and mandatory confirmation before sending.

---

## Requirements

- **OS:** Windows 10 or Windows 11 (x64)
- **Python:** 3.12+ (pinned in `.python-version`)
- **Package Manager:** [uv](https://docs.astral.sh/uv/)

---

## Quick Start (Any Windows Laptop)

### Option 1: One-Click Automated Setup (Recommended)

1. **Clone or download the repository:**
   ```powershell
   git clone https://github.com/vishalulagu/DOT.git
   cd DOT
   ```

2. **Run `setup.bat`** (double-click `setup.bat` in File Explorer, or run `.\setup.bat` in terminal):
   - Automatically checks for `uv` and installs it if missing.
   - Automatically downloads Python 3.12 (if needed via `.python-version`), creates `.venv`, and runs `uv sync` for all dependencies.

3. **Launch DOT:**
   ```powershell
   uv run dot
   ```

### Option 2: Manual Setup with `uv`

```powershell
git clone https://github.com/vishalulagu/DOT.git
cd DOT
uv sync
uv run dot
```

Alternative launch options:
- Module launch: `uv run python -m dot`
- Windowless launcher: `uv run pythonw src/dot/launch.pyw`
- Smoke check (opens HUD, verifies QWebChannel readiness, and exits): `uv run dot --smoke-test`

---

## Connecting AI Providers

Open **Settings → Providers** inside DOT:

### Option A: ChatGPT Auth (ChatGPT Plus / Pro / Go / Business)
1. Select **ChatGPT Auth** from the **Provider** dropdown.
2. Click **Sign in with ChatGPT** — your browser opens `auth.openai.com` using PKCE OAuth (`dynamic_agent_client` + `ext_agent_host_id`).
3. Approve access in your browser. DOT encrypts your tokens locally with **Windows DPAPI** (`%LOCALAPPDATA%\DOT\chatgpt-auth.bin`), activates **ChatGPT Auth**, and fetches supported models automatically.
4. Use **Manage limits** to adjust app sharing caps in ChatGPT Settings, or **Disconnect** to revoke the session.

> **Note:** OpenAI's plan-sharing scope (`chatgpt.tokens.use.direct`) requires an eligible **ChatGPT Go, Plus, Pro, or Business** account. Free ChatGPT accounts cannot consume plan limits via OAuth.

### Option B: API Key or Local Server Providers
1. Select **OpenAI**, **Google Gemini**, **Anthropic Claude**, **NVIDIA NIM**, **OpenRouter**, **Groq**, or **+ Custom provider**.
2. Paste your API key (stored securely in **Windows Credential Manager**, never in plaintext `settings.json`). Leaving the key field blank preserves the saved key.
3. Click **Fetch models** (or enter a model ID manually), check **Enabled** and **Make active**, then click **Save** and **Test connection**.
4. Switch active models anytime from the footer model dropdown.

---

## Using Computer Use (Mouse & Keyboard GUI Control)

1. Make sure your active provider/model supports **Vision** (images), such as GPT-4o / GPT-5, Gemini Flash/Pro, Claude Sonnet, or a Vision-capable NIM/OpenRouter model.
2. In the footer bar, click **`GUI OFF`** to switch it to **`GUI ON`** (recommended with **`Perm · Full Access`** when you want uninterrupted multi-step GUI execution).
3. Ask DOT to perform on-screen tasks (e.g., open a browser/app, click UI buttons, fill forms, scroll, or type text).
4. Press **`Ctrl+Alt+Esc`** or click **■ STOP** at any time to immediately halt mouse/keyboard automation.

---

## Skills & Memory

Manage everything from **Settings → Skills** and **Settings → Memory**:

- **Skills (`SKILL.md`):**
  - Workspace starter skills live in [skills/README.md](skills/README.md) (`daily-briefing`, `self-builder`, `tanglish-voice`, `windows-diagnostics`).
  - User-created skills live in `%LOCALAPPDATA%\DOT\skills\<skill-name>\SKILL.md` (customizable folder path in **Settings → Skills**).
  - Invoke a skill explicitly with `/skill <name>` or let trigger phrases match automatically.
- **Instructions Memory:** Persistent rules (`global`, `chat`, `tools` scopes) injected into every turn.
- **Long-Term Memory:** Durable user facts, preferences, and project context searchable via `remember` / `recall` / `forget` or auto-learned from explicit cues.
- **Self-Improvement Memory:** Learns from tool failures and user corrections; click **Reflect & improve now** (or enable **Auto-reflect after chats**) to distill lessons from recent conversations.

---

## Voice Setup & Downloads

Open **Settings → Voice**:

- **Speech Recognition (STT):** Select your input microphone, Whisper model (`tiny`, `base`, `small`, `medium`, `large-v3-turbo`), and language (`Auto-detect`, `English`, `Tamil`). Click **Download Whisper model** once to cache weights locally under `%USERPROFILE%\.cache\huggingface\hub` for offline transcription.
- **Speech Output (TTS):**
  - Local offline **Piper** voices: place `.onnx` + `.onnx.json` files in `%LOCALAPPDATA%\DOT\voices\piper`.
  - **ElevenLabs** real-time streaming: enable **Allow network speech** and save your ElevenLabs API key in Windows Credential Manager.
  - **Edge TTS** (supports Tamil neural voices `ta-IN-PallaviNeural` / `ta-IN-ValluvarNeural`): enable **Allow network speech**.
  - **Windows SAPI (`pyttsx3`)**: works offline out of the box.
- **Controls:** **Mic ON/OFF** (continuous Silero VAD listening), **Hold to talk**, global Push-to-Talk (`Ctrl+Alt+Space`), and optional **`Hey DOT`** wake word.

---

## Permissions, Hotkeys & Security

- **Access Modes (Footer or Settings → Permissions):**
  - **Scoped:** File tools restricted to configured working folders (default: `Downloads`) and safe document types (`.txt`, `.md`, `.csv`, `.log`, `.png`); `shell` restricted to `ver` and `Get-Date`.
  - **Ask:** All local drives accessible with explicit approval prompt per file/folder/shell action.
  - **Full Access:** Direct tool execution while critical Windows OS / Program / AppData folders remain read-only (writes/deletes always require explicit approval).
- **Protected Targets:** DOT's own config/data directory (`%LOCALAPPDATA%\DOT`), `.ssh`/`.aws`/`.gnupg`/`.kube` folders, reparse points, destructive system commands, encoded PowerShell payloads, private/loopback `fetch_page` SSRF targets, and security/password UI dialogs are always blocked.
- **Default Global Shortcuts (configurable in Settings → General):**
  - **Emergency STOP:** `Ctrl+Alt+Esc`
  - **Push-to-Talk:** `Ctrl+Alt+Space`
  - **Fullscreen:** `F11`

---

## User Data Locations (Stored Locally Only)

| Data | Location |
| --- | --- |
| Non-secret settings | `%LOCALAPPDATA%\DOT\settings.json` |
| Chat history, notes, reminders, audit, memory & lessons | `%LOCALAPPDATA%\DOT\desktop.sqlite3` |
| User skills folder | `%LOCALAPPDATA%\DOT\skills\` |
| Rotating redacted diagnostic logs | `%LOCALAPPDATA%\DOT\Logs\dot.log` |
| Local Piper voice models | `%LOCALAPPDATA%\DOT\voices\piper\` |
| API keys, custom headers & ElevenLabs key | Windows Credential Manager (`DOT.Desktop`) |
| ChatGPT Auth OAuth tokens | `%LOCALAPPDATA%\DOT\chatgpt-auth.bin` (Windows DPAPI encrypted) |
| ChatGPT Auth persistent host ID | `%LOCALAPPDATA%\DOT\chatgpt-host.json` |

All local data, logs, `.venv`, caches, and encrypted credential files are excluded from Git via `.gitignore`.

---

## Development & Packaging

```powershell
# Run automated tests
uv run pytest

# Lint & formatting checks
uv run ruff check .

# Strict type checking
uv run mypy src/dot

# Build wheel and source distribution
uv build
```

### Architecture Overview

- `src/dot/ui/` — PySide6 frameless window, tray/hotkeys (`main_window.py`), QWebChannel bridges (`provider_bridge.py`, `desktop_bridge.py`, `voice_bridge.py`, `memory_bridge.py`), and sandboxed local HUD assets (`src/dot/ui/web/`).
- `src/dot/providers/` — Native OpenAI, ChatGPT Auth (OAuth PKCE + Responses API), Gemini, Anthropic, and OpenAI-compatible streaming adapters (`client.py`, `chatgpt_auth.py`, `runtime.py`, `chain.py`, `profiles.py`).
- `src/dot/core/` — Unified LangGraph turn & ReAct desktop/GUI orchestration (`workflow.py`), tool planner (`agent.py`), skills & 3-layer memory (`skills.py`, `memory.py`), narration, and redacted logging.
- `src/dot/platform/` — Windows APIs, hotkeys, telemetry (`desktop.py`, `windows.py`), and Win32 `SendInput` GUI automation + screen capture (`gui.py`).
- `src/dot/tools/` & `src/dot/security/` — Tool registry (`registry.py`), SSRF-safe web search/fetch (`web.py`), permission policy engine (`permissions.py`), and SQLite audit journal (`audit.py`).

---

## Troubleshooting

- **Global hotkey unavailable:** Another app already registered the shortcut. Change **Emergency STOP** or **Push-to-Talk** in **Settings → General**.
- **Microphone denied or missing:** Allow microphone access in Windows Privacy Settings, check the selected input device in **Settings → Voice**, and click **Refresh devices**.
- **Tamil voice playback:** Built-in Windows SAPI often only ships English voices. Enable **Allow network speech** for Tamil Edge TTS (`ta-IN-PallaviNeural`) or add a Tamil Piper `.onnx` model to `%LOCALAPPDATA%\DOT\voices\piper\`.
- **ChatGPT Auth limit or sign-in errors:** Confirm your ChatGPT account has an active Plus/Go/Pro/Business plan and that you approved the usage-sharing permission in the browser prompt. Use **Manage limits** in **Settings → Providers → ChatGPT Auth** to check weekly app limits.
- **Invalid settings on startup:** DOT preserves `%LOCALAPPDATA%\DOT\settings.json` rather than overwriting it. Repair or rename the file and relaunch.
