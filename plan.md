# DOT implementation plan

Build a Windows 10/11 desktop assistant that accepts typed and spoken commands, streams replies in the user's language, and acts on the user's own computer through permission-checked tools. A single native window hosts the HUD, settings, approvals and emergency stop. The companion [to-do.md](to-do.md) tracks implementation and verification. Phases 1 through 3 are complete. Phases 4 through 6 are pending.

## Architecture and decisions

| Area | Implementation decision |
| --- | --- |
| Project | Use this folder as the repository root. Target Python 3.12+ with a `src/dot` package. Use uv exclusively for dependencies, development commands and packaging. Commit `pyproject.toml` and `uv.lock`. |
| Desktop and HUD | PySide6 owns the window, tray, hotkeys and lifecycle. QWebEngineView loads packaged HTML, CSS, vanilla JS, three.js and fonts from `src/dot/ui/web/`. Use local assets with no CDN, Node or frontend build step. QWebChannel exposes typed application actions and display events. |
| Concurrency | Start with qasync for Qt and asyncio integration, async httpx for providers, and workers for blocking audio inference and OS operations. Track active work by request ID so a stop or late callback cannot resume a cancelled action. |
| Storage | Validate nonsecret settings with pydantic v2 and persist them as JSON in the user profile. Store secrets, including sensitive custom headers, in OS keyring. Use SQLite for conversation history, tool audit, notes and reminders. Redact sensitive fields before writing rotating structured logs or audit records. |
| Providers | Keep OpenAI, Gemini and Anthropic native adapters and one shared OpenAI-compatible adapter for NVIDIA NIM, OpenRouter, Groq and multiple custom endpoints. Normalize text deltas, tool calls, completion and errors behind one interface. Users choose their provider and model in the HUD. A real-key test is a Phase 3 checkpoint. |
| Action authority | The agent proposes schema-validated calls. A Python permission layer checks the exact action, arguments, user request, directory scope and tool policy immediately before execution. SAFE can run automatically, CONFIRM needs one approval bound to that action, BLOCKED always wins. Treat files, web pages and tool results as data. |
| Voice | Default to local faster-whisper with VAD and push-to-talk. Make wake word optional. Prefer local Piper TTS, with configurable Edge TTS and pyttsx3 fallbacks. Only use network speech services when enabled by the user. Expose installed voices and model availability in settings. Cloud STT is a later option. |
| Platform boundary | Put OS integrations behind `dot/platform/`. Implement and verify Windows first. Surface capability availability for future macOS and Linux adapters. |

## Runtime flow

1. The command bar or finalized speech transcript creates a user turn. The HUD shows the active provider/model and starts streaming the reply.
2. The agent assembles normalized provider events. For a complete tool proposal it validates the arguments, evaluates permissions and prompts in the HUD when required. Denial, cancellation and execution outcomes return as explicit events.
3. The agent can use tool results to finish the original request. Its audit records carry the time, redacted arguments, permission decision and outcome. Optional speech playback drives the globe and can be interrupted.
4. The emergency stop interrupts generation, speech and active tools, dismisses pending approvals and clears queued actions. Already-completed OS actions persist. Retrying a chat or switching providers must never repeat a completed action.

## Delivery sequence

| Phase | Runnable increment | Exit demonstration |
| --- | --- | --- |
| 1. Scaffold | uv entry points, settings, keyring, logging and local HUD shell | Launch the native window with both supported commands and reload a saved preference. |
| 2. HUD | Complete panel layout, interactive controls and reactive globe using mock events | Demonstrate all four globe states, keyboard navigation and reduced motion. Measure the 60 fps target on a recorded Windows configuration. |
| 3. Providers | Settings, discovery, active model switching and streaming chat | Complete a real conversation with at least one provider. Exercise cancellation, actionable errors and optional fallback. |
| 4. Agent and tools | Permission-checked desktop tools, approval flow, emergency stop and audit | Open Notepad, list Downloads and approve or deny a recycle-bin delete on a disposable file. Verify blocked actions and interruption. |
| 5. Voice | Device selection, local transcription, speech, push-to-talk, optional wake word and barge-in | Run real English, Tamil and Tanglish voice turns. Confirm the action, spoken reply where a suitable voice is available, and visible mic state. |
| 6. Polish and delivery | Window/tray lifecycle, history, settings, packaging notes and final documentation | Verify clean setup and restart on Windows, complete the regression checks and record supported features and limitations. |

## Execution rules

Follow the phases in order. Verify current upstream APIs when implementing each integration, lock the resolved dependencies, and record material decisions in the README. After each phase launch the app, exercise its exit demonstration, run tests, lint and type checks, fix failures and commit the runnable increment. Record results and the commit in [to-do.md](to-do.md). Record missing keys, microphones or voices when they affect a check. Choose configurable hotkeys during implementation after checking for Windows conflicts.

## HUD visual reference

Use the supplied landscape HUD image as the Phase 2 style reference. Its focal point is a large Earth centered between two narrow stacks of telemetry panels. Build continents from fine gray-white points over dark oceans, with thin latitude and longitude lines. Concentrate amber light at active data spikes and use occasional thin red trajectories. Keep the surrounding field near-black, with faint grid lines and short ruler ticks along the edges.

Give the left column to DOT's live stats and active model, and the right column to its transcript, tools and timers. Borrow the image's fine horizontal dividers, compact counters and monochrome plots. Use original DOT branding, readable labels and a dedicated bottom command bar. Preserve enough room for streaming conversation and keyboard focus as the window resizes.
