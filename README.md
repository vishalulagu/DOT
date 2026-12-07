# DOT

Windows 10/11 desktop assistant with a native PySide6 + WebGL HUD, multi-provider streaming chat, permission-checked desktop tools, local `faster-whisper` speech recognition, and multi-engine TTS playback.

## Run

From the repository root with [uv](https://docs.astral.sh/uv/) installed:

```powershell
uv sync
uv run dot
```

- Module launch: `uv run python -m dot`
- Smoke check (opens the native window, waits for QWebChannel readiness, and exits): `uv run dot --smoke-test`
- Run tests and static checks:
  ```powershell
  uv run pytest
  uv run ruff check .
  uv run mypy src/dot
  ```

## Connect a provider

1. Open **Settings → Providers**. Select OpenAI, Google Gemini, Anthropic Claude, NVIDIA NIM, OpenRouter, Groq, or **+ Custom provider**. Custom endpoints use an OpenAI-compatible API base URL (HTTPS required except loopback).
2. Enter your API key and save. Blank key fields preserve existing credentials. Extra headers accept a JSON object and are stored in Windows Credential Manager alongside API keys.
3. Click **Fetch models** or enter a model ID manually. Set output token limits, check **Enabled** and **Make active**, and save. Click **Test connection** to verify live inference.
4. Switch active models from the bottom selector. Recent conversation turns persist in SQLite and restore across restarts. Optional fallback retries another enabled provider on transient failures before any reply text is emitted.

## Voice and model downloads

- Open **Settings → Voice** to select input/output audio devices, Whisper model size (`tiny`, `base`, `small`, `medium`, `large-v3-turbo`), language (`Auto-detect`, `English`, `Tamil`), optional **Hey DOT** wake word, and TTS engine/voice/speed.
- Click **Download Whisper model** once to cache `faster-whisper` weights locally under `%USERPROFILE%\.cache\huggingface\hub` for offline transcription with Silero VAD utterance boundaries.
- Use **Mic off / Mic on** for continuous VAD listening, **Hold to talk** in the footer, or the global Push-to-Talk shortcut (default `Ctrl+Alt+Space`). When **Hey DOT** is unavailable (no cached model or microphone), Push-to-Talk stays active as the visible fallback.
- TTS prefers local Piper `.onnx` + `.onnx.json` models in `%LOCALAPPDATA%\DOT\voices\piper`, falls back to Edge TTS (including Tamil neural voices) only when **Allow network Edge TTS** is enabled, and otherwise uses offline Windows SAPI / `pyttsx3`. Typing in the command bar, speaking with the mic active, or pressing **STOP** interrupts playback immediately.

## Desktop tools, permissions & hotkeys

- **Direct commands** run locally without a model: `open notepad`, `open calculator`, `list files in downloads`, `delete <path>`, `recycle <path>`, and `/tool <name> <json>`.
- **Planned desktop actions:** prefix natural-language requests with `/do ` to propose up to four schema-validated calls using the active enabled provider. File contents, web pages, and tool outputs stay out of follow-up model prompts.
- **Permissions (Settings → Permissions):** configure allowed working directories (default: `Downloads`), **Ask before every action**, and per-tool `SAFE` / `CONFIRM` / `BLOCKED` overrides. System directories, hidden/reparse paths, non-document extensions, and private/loopback network fetches are blocked.
- **Window & tray controls:** custom title bar supports move/drag, double-click maximize/restore, **Compact** orb mode (hides side telemetry panels), **Pin** (always on top), **Tray** minimize, **Max**, **Fullscr** (`F11`), **Minimize**, and **Close**. Configure **Close button minimizes to system tray**, accent color (`Amber`, `Teal`, `Ice`), animation intensity, reduced motion, and global shortcuts in **Settings → Appearance** and **Settings → General**.
- **Default global hotkeys:**
  - Emergency **STOP**: `Ctrl+Alt+Esc` (cancels streaming, stops TTS, terminates running tool processes, dismisses approvals, and drops queued actions)
  - **Push-to-Talk**: `Ctrl+Alt+Space`

## User data paths

- Settings JSON: `%LOCALAPPDATA%\DOT\settings.json`
- SQLite history, notes, reminders & tool audit: `%LOCALAPPDATA%\DOT\desktop.sqlite3`
- Rotating redacted diagnostic logs: `%LOCALAPPDATA%\DOT\Logs\dot.log`
- Local Piper voices: `%LOCALAPPDATA%\DOT\voices\piper`
- Secrets (API keys & custom headers): Windows Credential Manager (`keyring`)

## Decisions

- **Local WebEngine sandbox:** Requests are restricted via `QWebEngineUrlRequestInterceptor` to packaged assets in `src/dot/ui/web/` and `qrc:///qtwebchannel/qwebchannel.js`. `LocalStorageEnabled`, `LocalContentCanAccessRemoteUrls`, `JavascriptCanOpenWindows`, and `HyperlinkAuditingEnabled` are disabled.
- **Secret isolation:** Windows Credential Manager stores all secrets. JSON settings reject unknown fields (`extra="forbid"`) and are atomically replaced; invalid settings files are preserved for manual repair. Logs emit allowlisted event names only, and SQLite tool audits redact paths and text payloads.
- **Compact orb mode:** Included as a toggleable HUD layout (`body.compact`) that hides the side telemetry/transcript columns while preserving the centered Earth orb, state selector, and bottom command/voice/STOP bar.
- **Concurrency:** `qasync` bridges PySide6 and `asyncio`; blocking Whisper transcription, TTS synthesis, and `sounddevice` I/O run in worker threads, while recycle-bin and diagnostic shell tools run in isolated subprocesses with cancellation timeouts.

## Windows packaging notes (uv)

- **Build wheel / sdist:** `uv build` (uses `uv_build` with `src/dot` layout).
- **Bundled HUD & runtime assets:** Ensure package data includes `src/dot/ui/web/` (`index.html`, `shell.css`, `*.js`, `vendor/three.min.js`, `fonts/*.ttf`, license files) as well as PySide6 Qt WebEngine resources (`QtWebEngineProcess.exe`, `resources/`, `translations/qtwebengine_locales/`).
- **Voice runtime dependencies:** `faster-whisper` uses `ctranslate2` and `onnxruntime` (CPU `int8` by default to avoid missing system CUDA/cuDNN DLLs) plus `av` (PyAV) and `sounddevice` (PortAudio). Whisper models and optional Piper `.onnx` voices are cached outside the package in user directories so the packaged binary stays compact.

## Troubleshooting

- **Global hotkey unavailable:** Another app registered the shortcut; change **Emergency STOP** or **Push-to-Talk** shortcuts in **Settings → General**.
- **Microphone denied or disconnected:** Enable microphone access in Windows Privacy Settings, check the selected device in **Settings → Voice**, and click **Refresh devices**.
- **Tamil speech output:** Windows default SAPI voices only include English (`Hazel` / `Zira`) on many setups. Enable **Allow network Edge TTS** for Tamil neural voices (`ta-IN-PallaviNeural`, `ta-IN-ValluvarNeural`) or install a local Tamil Piper `.onnx` voice in `%LOCALAPPDATA%\DOT\voices\piper`.
- **Invalid settings on startup:** DOT preserves `%LOCALAPPDATA%\DOT\settings.json` instead of overwriting it. Repair or rename the file and relaunch.
