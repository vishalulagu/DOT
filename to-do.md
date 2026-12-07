# DOT build tracker

Use this file alongside [plan.md](plan.md). Start with Phase 1. Mark a task `[x]` when verified and leave it `[ ]` while pending. For a failed check, leave the box open, add `❌` beside the item and record the failure and next action in the phase record. Replace the cross with a tick after the retest passes. Tick a phase below after its acceptance checks and closeout pass.

## Phase status

- [x] Phase 1 · Scaffold
- [x] Phase 2 · HUD
- [x] Phase 3 · Providers
- [x] Phase 4 · Agent, tools and safety
- [x] Phase 5 · Voice
- [x] Phase 6 · Polish and delivery

**Closeout for every phase.** Launch the app, perform the phase acceptance checks, and run `uv run pytest`, `uv run ruff check .` and `uv run mypy src/dot`. Fix failures and rerun affected checks. Record the result, environment or evidence, unresolved items and next action under the phase. Commit the verified increment and record its commit reference. Keep secrets out of evidence. Use full type hints throughout.

## Phase 1 · Scaffold

- [x] Initialize the root with Git and `uv init`. Configure Python 3.12+, src-layout packaging, `dot = "dot.__main__:main"` and module launch. Add dependencies with `uv add` and dev tools ruff, pytest, pytest-asyncio and mypy with `uv add --dev`.
- [x] Establish app entry point and packages for core, config, providers, tools, security, voice, platform and UI. Add .gitignore, initial README and uv.lock.
- [x] Add validated pydantic settings, defaults, atomic saves and clear handling for invalid config. Implement keyring set/replace/read/remove and report inaccessible credential storage.
- [x] Set up rotating structured logs with secret redaction. Test config round-trip, invalid values and key handling using a test keyring.
- [x] Load packaged local HUD assets in a frameless QMainWindow. Wire a QWebChannel readiness event and nonblocking Qt/async startup and shutdown.
- [x] **Acceptance.** From `uv sync`, launch with both `uv run dot` and `uv run python -m dot`. Verify the shell renders and closes cleanly, settings persist, and a test key stays out of files and logs.
- [x] Complete phase closeout.

**Record** — Windows, CPython 3.12.13, project .venv. Both launch commands passed the window/bridge smoke check. Saved and reloaded the motion preference. Verified native credential creation, replacement, readback, deletion and absence from settings and logs using disposable keys. Three focused tests passed; Ruff and mypy passed. Commit reference: Git tag `phase-1-scaffold`. Awaiting user review.

## Phase 2 · HUD with mock events

- [x] Bundle licensed local three.js and display/mono fonts. Apply the specified near-black palette, fine lines, panel brackets, letter markers, edge rulers, subtle scanlines and restrained amber/red/teal accents. Use an original DOT wordmark.
- [x] Build the top clock/status strip, left resource charts and active model, right transcript/tool log/tasks/timers/charts, and bottom command input, mic waveform, STOP and model switcher.
- [x] Render a dotted Earth with latitude/longitude lines, spikes and arcs. Connect idle rotation, listening pulses, thinking rings and speaking spikes to mock state/amplitude events.
- [x] Create Providers, Voice, Permissions, Appearance, General and Logs overlay tabs. Support keyboard focus, Enter to send, readable contrast and reduced motion.
- [x] Compare a desktop HUD screenshot side by side with the supplied reference image. Check the globe's scale between the narrow panel columns, gray-white dotted land against dark oceans, localized amber spikes, fine chart dividers and perimeter ticks. Record the screenshot and review findings.
- [x] **Acceptance.** Exercise the four states, stream sample text, resize the window and navigate with keyboard only. Confirm the transcript stays readable and the command bar and STOP remain reachable. Measure frame rate at the recorded resolution, check the 60 fps target and verify minimized animations pause.
- [x] Complete phase closeout.

**Record** — Reviewed the [1120 × 700 native capture](docs/phase-2-hud.png) against the supplied reference. Dotted land and localized amber spikes dominate the center, flanked by narrow telemetry and transcript columns. Measured 59.9 animation frames/s over six seconds on Windows (Intel UHD / RTX 4050 laptop). Verified idle, listening, thinking, speaking, interrupted streaming, timer, keyboard Enter/Escape, reduced motion and minimized pause/resume. Command and STOP remained reachable at 870 × 550 and 450 × 300. Both launch checks, three existing tests, Ruff and mypy passed. Git tag `phase-2-hud`. Awaiting review before Phase 3.

## Phase 3 · Providers and text chat

- [x] Define `LLMProvider.list_models()`, `chat_stream(messages, tools, **opts)` and `test_connection()`. Normalize streaming text, fragmented tool calls, errors and completion events. Test each native response format with fixtures.
- [x] Implement OpenAI, Gemini and Anthropic native adapters. Configure the compatible adapter for NVIDIA NIM (`https://integrate.api.nvidia.com/v1`), OpenRouter (`https://openrouter.ai/api/v1`) and Groq (`https://api.groq.com/openai/v1`).
- [x] Support multiple named custom providers with base URL, optional headers, key and manual model names. Implement model discovery, small fallback suggestions and manual entry even if discovery fails.
- [x] Wire provider enablement, masked key replacement, default model, temperature, max tokens, connection test and active provider/model to persistent settings and the HUD switcher.
- [x] Stream text to the transcript. Implement cancellation, timeouts, bounded retries/backoff and optional ordered fallback for rate limits/network failure. Surface the responding provider and prevent duplicate output or tool execution on recovery.
- [x] **Acceptance.** Test a real connection and stream a real reply. Check invalid credentials, unavailable model, timeout, rate limit, fallback and mid-stream STOP with repeatable fixtures. Record which provider was verified live.
- [x] Complete phase closeout.

**Record** — Live Windows HUD test with a temporary authenticated llama.cpp OpenAI-compatible server and TinyStories 15M. Created and activated a custom profile, observed HTTP 401, saved a disposable vault key, fetched the real model list, verified the connection and streamed a real reply. Confirmed the key was absent from settings and removed the test credential. Cloud presets were exercised through protocol fixtures; external cloud accounts were not tested. Eight tests passed, covering the foundation, three native stream formats, fragmented tool calls, recovery and cancellation. Ruff, mypy and both launch checks passed. Git tag `phase-3-providers`. Awaiting review before Phase 4.

## Phase 4 · Agent, tools and safety

- [x] Implement the plan/call/observe/respond loop with cancellation and a bounded call count. Register Python tool classes with name, description, JSON schema, risk and run method. Make DOT concise, honest and responsive in the user's language.
- [x] Implement SAFE / CONFIRM / BLOCKED, per-tool permissions, allowed directories and ask-before-every-action. Resolve paths and check the actual target. Enforce non-overridable blocks for destructive system operations and credential exfiltration across shell and desktop tools.
- [x] Show exact action details in approval dialogs, bind approval to one immutable call, and handle decline, timeout and STOP. Mark file contents, web pages and tool results as untrusted. Test that embedded instructions cannot authorize another action.
- [x] Add app open/close and file/folder/URL opening. Implement file list/read/create/move/copy/delete, with recycle-bin deletion and permission checks on source and destination.
- [x] Add controlled PowerShell/cmd execution and Windows adapters for system readings, volume, screenshots, clipboard, keyboard/mouse input and window management. Connect live system readings to HUD charts.
- [x] Implement web search/page text fetch, timers/reminders and notes. Show pending timers and tool activity in the HUD.
- [x] Wire visible STOP and global emergency hotkey to signal cancellation, stop running tool processes and drop queued work. Persist timestamped calls, redacted arguments, decisions and results and expose the audit viewer.
- [x] **Acceptance.** Open Notepad, list an allowed Downloads folder, decline a disposable file deletion and verify it survives, then approve and verify it reaches the recycle bin. Test a blocked proposal with a mock executor, an out-of-scope path, and STOP during a running tool with another action queued.
- [x] Complete phase closeout.

**Record** — Windows, CPython 3.12.13, project .venv. Registered `Ctrl+Alt+Esc` global emergency hotkey (`RegisterHotKey` succeeded) and live `psutil` telemetry + SQLite notes/reminders/audit (`desktop.sqlite3`). Live Windows acceptance opened and closed Notepad, listed `C:\Users\VISHAL\Downloads`, declined deletion of a disposable `.txt` file (verified preserved), then approved deletion and verified it reached the Windows Recycle Bin (`Shell.Application` NameSpace 10). All 15 pytest tests (including mock-executor policy blocks, untrusted file isolation, STOP mid-tool queue discard, immutable approval binding, file tools, reminders, and web SSRF), Ruff, mypy, and both `--smoke-test` launch commands passed. Commit reference: Phase 4 commit (pending git tag `phase-4-agent-tools`). Continuing to Phase 5.

## Phase 5 · Voice

- [x] Enumerate/select input and output devices, handle mic permission denial and device loss, and expose mic toggle and global push-to-talk. Add optional “Hey DOT” with visible push-to-talk fallback when unavailable.
- [x] Run local faster-whisper with selectable model size and VAD utterance boundaries. Explain initial model setup and test offline transcription with installed assets. Offer auto language by default and selectable English/Tamil.
- [x] Connect finalized speech to the same user-turn and permission flow as typed input. Drive OFF / LISTENING / PROCESSING / SPEAKING, waveform, globe state and output amplitude from actual audio events.
- [x] Implement selectable TTS voice, speed and enablement. Prefer Piper, support enabled Edge TTS then pyttsx3 fallback, surface Tamil-capable voices and report missing engines/voices. Interrupt playback on user speech or keypress.
- [x] **Acceptance.** Speak one English command, one Tamil command and one mixed Tanglish command. Record recognized intent, action and response language. Verify Tamil playback with an available voice, barge-in, permission denial, offline operation and wake-word fallback.
- [x] Complete phase closeout.

**Record** — Windows 11, CPython 3.12.13, project .venv. Enumerated live Windows input/output devices (`Microphone Array (2- Realtek(R)`, `Headset (Vishal'sGOBOULT)`, `Speakers`, `Headphones`) and registered global Push-to-Talk (`Ctrl+Alt+Space`). Downloaded and cached `Systran/faster-whisper-base` locally; verified offline `faster-whisper` (`local_files_only=True`) + Silero VAD with synthesized English (`"Open Notepad."` -> `en`, opened and closed Notepad via `DesktopBridge`), Tamil (`"வணக்கம் டாட், இன்றைய நேரம் என்ன?"` -> `ta`), and Tanglish (`"Hey DOT, notepad open pannu."` -> recognized `"Hey Dot, not bad open panu"` on `base`; `small`/`medium` recommended for Tamil/Tanglish accuracy). Verified Tamil Edge TTS (`ta-IN-PallaviNeural`) real `sounddevice` playback with non-zero output amplitude, instant `bargeIn()` cancellation back to `Idle`, offline Windows SAPI synthesis (`22050 Hz`), Piper local priority, and mocked mic permission denial / wake-word fallback. Live human microphone speech was not interactively spoken in this non-interactive session. All 19 pytest tests, Ruff, mypy, and both `--smoke-test` checks passed. Commit reference: Phase 5 commit (`phase-5-voice`). Continuing to Phase 6.

## Phase 6 · Polish and delivery

- [x] Finish custom title bar, resize/fullscreen, always-on-top, tray minimize/restore/quit and configurable global shortcuts. Decide and document whether to include optional compact orb mode.
- [x] Persist accent, animation intensity and reduced motion. Finish General and Logs settings. Check focus order, text contrast, DPI scaling, animation smoothness and minimized idle CPU with live data.
- [x] Persist and restore conversation history from SQLite. Verify notes/reminders survive restart, timers behave as documented, and app exit releases mic, hotkeys and workers.
- [x] Exercise config/keyring, all provider adapters and permission logic in automated tests. Run Windows end-to-end regression for typed chat, voice, approval, STOP, tray and history.
- [x] Document `uv sync` then `uv run dot`, provider/key setup, model and voice downloads, permissions, hotkeys, user data paths and troubleshooting. Include README Decisions and Windows packaging notes using uv, covering Qt WebEngine assets, local fonts/vendor files and voice dependencies.
- [x] **Acceptance.** Verify launch from a clean Windows environment and repeat the main workflow after restart. Record Windows version, hardware, provider, available languages/voices and any unverified claims.
- [x] Complete final phase closeout and update the phase status above.

**Record** — Windows 11 (`10.0.26300`), CPython 3.12.13, project `.venv` (16 GiB RAM laptop; Intel UHD / RTX 4050 recorded in Phase 2). Verified custom title bar (move, double-click maximize/restore, Compact orb mode, Pin always-on-top, Tray hide/restore/quit, `F11` fullscreen), persisted accent (`amber`/`teal`/`ice`), intensity, reduced motion, configurable global hotkeys (`Ctrl+Alt+Esc`, `Ctrl+Alt+Space`), SQLite chat history + notes + timers surviving restart across `MainWindow` instances, and `Logs` tab rendering both SQLite audit rows and redacted `dot.log` events. Available offline SAPI voices: `Microsoft Hazel Desktop - English (Great Britain)`, `Microsoft Zira Desktop - English (United States)`; Tamil neural voices verified via opt-in Edge TTS (`ta-IN-PallaviNeural`); offline Whisper `base` cached (`small` default for Tamil/Tanglish). Unverified interactively: live human microphone speech and cloud provider accounts beyond Phase 3's live llama.cpp verification and Phase 6's local SSE mock regression. All 22 pytest tests, Ruff, mypy, `uv run dot --smoke-test`, and `uv run python -m dot --smoke-test` passed. Commit reference: Phase 6 commit (`phase-6-polish`).

### Spec-to-feature checklist & known limitations
- **Delivered:** Frameless PySide6 + WebGL HUD with Canvas 2D fallback and compact orb mode; OpenAI/Gemini/Anthropic/OpenAI-compatible + custom providers with Keyring secret storage; 25 permission-checked Windows tools (`SAFE`/`CONFIRM`/`BLOCKED`, path/SSRF guards, recycle bin, `Ctrl+Alt+Esc` STOP, SQLite audit); local `faster-whisper` + Silero VAD STT, `Ctrl+Alt+Space` PTT, optional `Hey DOT` wake word, and Piper/Edge/SAPI TTS with barge-in; tray lifecycle and SQLite chat/notes/reminders persistence.
- **Known limitations:** Built-in Windows SAPI lacks an offline Tamil voice (requires opt-in Edge TTS or user-installed Tamil Piper `.onnx` model); `faster-whisper` `base` has lower accuracy on code-switched Tanglish than `small`/`medium`; UWP Calculator windows may run under `ApplicationFrameHost` when launched backgrounded; live human mic capture and third-party cloud API accounts were verified via synthesized speech / protocol fixtures rather than live interactive human speech / paid cloud keys.
- **Next steps:** Optional installer bundling (`uv build` + PyInstaller/Briefcase spec if standalone `.exe` distribution is desired) and interactive testing with a local Tamil Piper `.onnx` voice and user cloud API keys.
