# DOT

Windows desktop assistant, Phase 4. The HUD streams real conversations from a selected provider, displays live system telemetry and reminders, and runs permission-checked desktop tools. A local preview remains available without credentials. Microphone capture and speech belong to Phase 5.

## Run

From the repository root with uv installed:

```powershell
uv sync
uv run dot
```

Module launch: `uv run python -m dot`. Use `uv run dot --smoke-test` to launch the same window and exit after the HUD connects. Dependencies are installed in the repository's .venv.

## Connect a provider

1. Open Settings → Providers. Select OpenAI, Gemini, Anthropic, NVIDIA NIM, OpenRouter, Groq or **+ Custom provider**. Custom endpoints use an OpenAI-compatible API base URL, including its version path when required. HTTPS is required except on loopback.
2. Enter your API key and save. Blank key fields retain the saved credential. Custom headers accept a JSON object and are also stored in Windows Credential Manager. Credentials are bound to the provider and its endpoint.
3. Click **Fetch models**, or type a model ID manually. Set the output limit, select **Enabled** and **Make active**, and save. **Test connection** sends a short inference request to the saved model. Leave temperature blank for the provider default.
4. Send a command or switch models from the bottom bar. **STOP** cancels an active stream. Chat context stays in memory for the session. Switching providers sends recent completed turns with the next message. Optional fallback sends the same conversation to another enabled provider after transient failures, before any reply content arrives.

Live verification used a temporary local llama.cpp server with a real TinyStories model and a disposable API key. The server is only a verification dependency. Cloud presets require the user's own provider access.

## Desktop tools & safety

- Direct commands run locally without a model: `open notepad`, `open calculator`, `list files in downloads`, `delete <path>`, `recycle <path>`, and `/tool <name> <json>`.
- Prefix natural-language desktop requests with `/do ` to plan up to four tool calls using the active enabled provider. File contents, web pages and tool outputs stay out of follow-up model prompts.
- Configure allowed working directories (default: `Downloads`), **Ask before every action**, and per-tool `SAFE` / `CONFIRM` / `BLOCKED` overrides in Settings → Permissions. System folders, hidden/reparse paths, non-document extensions and private network fetches are blocked.
- Risky actions require per-call confirmation bound to the exact resolved target. Press **STOP** or the global `Ctrl+Alt+Esc` shortcut to cancel active generation, terminate running tool processes and discard queued actions.
- Timestamped redacted tool audit records, notes and reminders persist in `%LOCALAPPDATA%\DOT\desktop.sqlite3`, and recent actions are browsable in Settings → Logs.

## Decisions

- The local WebEngine profile is ephemeral. Requests are restricted to the packaged shell assets and Qt's WebChannel script. The HUD bridge signals readiness, shares minimized state and saves the reduced-motion preference.
- Windows Credential Manager is the selected secret backend. JSON settings accept declared nonsecret fields only. Preferences are atomically replaced. An invalid file is preserved so the user can repair or rename it.
- Settings live in `%LOCALAPPDATA%\DOT\settings.json`; rotating event logs are under `%LOCALAPPDATA%\DOT\Logs`; tool audit records, notes and reminders live in `%LOCALAPPDATA%\DOT\desktop.sqlite3`. Logs serialize allowlisted event names only. Microphone capture and speech belong to Phase 5.
- The Qt event loop hosts asyncio through qasync. Check [the tracker](to-do.md) for verification and remaining phases.

## HUD assets

Three.js r160 is bundled under MIT. Rajdhani SemiBold and Share Tech Mono are bundled under the SIL Open Font License. License files accompany the assets. The globe samples public-domain Natural Earth 1:110m land polygons. Qt loads all assets locally. The primary renderer uses WebGL with an orthographic Canvas 2D fallback.
