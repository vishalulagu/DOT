# DOT

Windows desktop assistant, Phase 2. The native HUD previews the assistant with simulated telemetry, model selection, a streaming transcript and a timer. Type any command and press Enter, use Mic to preview listening, or select a globe state directly. STOP interrupts the preview. Settings → Appearance saves reduced motion.

## Run

From the repository root with uv installed:

```powershell
uv sync
uv run dot
```

Module launch: `uv run python -m dot`. Use `uv run dot --smoke-test` to launch the same window and exit after the HUD connects. Dependencies are installed in the repository's .venv.

## Decisions

- The local WebEngine profile is ephemeral. Requests are restricted to the packaged shell assets and Qt's WebChannel script. The HUD bridge signals readiness, shares minimized state and saves the reduced-motion preference.
- Windows Credential Manager is the selected secret backend. JSON settings accept declared nonsecret fields only. Preferences are atomically replaced. An invalid file is preserved so the user can repair or rename it.
- Settings live in `%LOCALAPPDATA%\DOT\settings.json`; rotating event logs are under `%LOCALAPPDATA%\DOT\Logs`. Logs serialize allowlisted event names only. Desktop tools, microphone and provider connections belong to later phases.
- The Qt event loop hosts asyncio through qasync. Check [the tracker](to-do.md) for verification and remaining phases.

## HUD assets

Three.js r160 is bundled under MIT. Rajdhani SemiBold and Share Tech Mono are bundled under the SIL Open Font License. License files accompany the assets. The globe samples public-domain Natural Earth 1:110m land polygons. Qt loads all assets locally. The primary renderer uses WebGL with an orthographic Canvas 2D fallback.
