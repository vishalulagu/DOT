# DOT

Windows desktop assistant, Phase 1. The frameless local shell has a draggable title bar, resize grip, minimize and close buttons, and a saved reduced-motion preference. The animated HUD is scheduled for Phase 2.

## Run

From the repository root with uv installed:

```powershell
uv sync
uv run dot
```

Module launch: `uv run python -m dot`. Use `uv run dot --smoke-test` to launch the same window and exit after the HUD connects. Dependencies are installed in the repository's .venv.

## Decisions

- The local WebEngine profile is ephemeral. Requests are restricted to the packaged shell assets and Qt's WebChannel script. The only custom bridge method signals readiness.
- Windows Credential Manager is the selected secret backend. JSON settings accept declared nonsecret fields only. Preferences are atomically replaced. An invalid file is preserved so the user can repair or rename it.
- Settings live in `%LOCALAPPDATA%\DOT\settings.json`; rotating event logs are under `%LOCALAPPDATA%\DOT\Logs`. Logs serialize allowlisted event names only. Desktop tools, microphone and provider connections belong to later phases.
- The Qt event loop hosts asyncio through qasync. Check [the tracker](to-do.md) for verification and remaining phases.
