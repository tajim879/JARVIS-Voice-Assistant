# JARVIS Part 11 — Architecture Analysis

## 1. Android app (`com.jarvis.assistant`, single module `:app`)

```
JarvisApp (Application, singleton preferences)
 ├─ ui/            MainActivity + Home/Chat/Settings/Updates fragments, Memory, Math, Currency,
 │                 Advanced (Pro Capabilities, built programmatically — no layout XML),
 │                 Security/ConfirmActivity, Popup/AnswerPopupActivity, Orb/HUD WebViews
 ├─ background/    JarvisConversationService (3,526 L foreground service = the "brain"),
 │                 JarvisTileService
 ├─ network/       GeminiLiveWebSocket (975 L)
 ├─ audio/         recorder, player, Vosk wake word, owner-voice, headset routing, SFX
 ├─ automation/    accessibility service (1,972 L), agent engine, command parser/executor,
 │                 phone control, contacts, WhatsApp, YouTube, notification features
 ├─ vision/        screen capture, visual task orchestrator (1,523 L), UI grounding, camera
 ├─ data/          AppPreferences, Room (MemoryDatabase v1), ChatRepository, Gemini models
 ├─ pro/           PART 11: ProTools, PhoneLink, CodeWorkspace+JsSandbox, PluginManager,
 │                 ScheduleSystem/BootReceiver, OfflineAssistant, Planner, VisionAssistant
 ├─ security/      PART 11: SecurityGate
 └─ util/          prompt generation, Gemini REST, math, currency, launchers, location/weather
```

**Tool dispatch path (traced):** Gemini Live tool call → `FeatureTools.handles()`/`execute()` (`automation/features/FeatureTools.kt:41,164-176`) → `ProTools` or `PluginManager` → (risky actions) `SecurityGate.approve()` → `ConfirmActivity` → (PC actions) `PhoneLink.call()` → PC agent.
Declarations are merged at `FeatureTools.kt:69-70`, so adding a tool = add a declaration + a `when` branch.

**Architecture observations**
* Two God-classes (`JarvisConversationService`, `JarvisAccessibilityService`, together ~5.5 k lines) concentrate risk; Part 12 should add code in new files and hook in minimally rather than edit these.
* No DI, no ViewModel use beyond `MainViewModel`; global singletons (`object`s, `JarvisApp.instance`) — fine for this size, hard to unit-test.
* Persistence is split across: Room (memories), several SharedPreferences files (plain), one EncryptedSharedPreferences (YouTube), JSON files (`files/plugins`, `files/workspace`).
* Android manifest: 15 activities, 2 receivers, 4 services; FGS types `microphone|mediaPlayback|mediaProjection`.
* Build: single module, ViewBinding on, kapt for Room, Java/Kotlin 17, min 26 / target 34.

## 2. PC Agent (Part 11) — current design
Single Python file, stdlib only (+ optional `cryptography` for the cert), 333 lines:
`argparse → load_token → ensure_certificate → ThreadingHTTPServer(TLS) → Handler routes`. Global mutable `STATE` dict, console-only UI, `print` logging, no persistence of logs, no tests, started by double-click or `run_agent.bat/.sh`.

**Limits for a desktop app:** no event bus / callbacks, logging goes to `print` (breaks under a windowed/no-console build), server start is blocking in `main()`, config is not structured, all policy lives in one regex.

## 3. Upgrade path to a graphical desktop application

| Layer | Design | Reason |
|---|---|---|
| `core/config` | JSON config, versioned, restrictive file permissions | Replace ad-hoc `config.json` + globals |
| `core/certs` | Same cert/pinning scheme; add regenerate action | Phone pins fingerprint — keep format |
| `core/policy` | Normalise → classify (`allow` / `confirm` / `deny`) commands; path guard reused | Fix A-01; enable PC-side approval |
| `core/server` | Same routes/JSON, started/stopped on a background thread, emits events | GUI control + wire compatibility |
| `core/audit` | Append-only JSONL log + in-memory ring for the GUI | Persistent audit trail |
| `gui` | Tkinter (stdlib, no install): dashboard, pairing code + copy, workspace picker, start/stop, live activity log, approvals dialog, settings | Works in a frozen .exe; zero new dependencies |
| packaging | PyInstaller `--noconsole` spec + build script | Replaces the missing .exe/CI |

**Constraint found in the sandbox:** `tkinter` is not installed here, so GUI code can be syntax-checked but not rendered or clicked. The core is GUI-free precisely so it can be fully tested without a display.

## 4. Android ↔ PC data flow
```
Voice → Gemini → tool call pc_run → SecurityGate (phone Allow/Deny, 35 s) →
PhoneLink (pinned TLS + X-Jarvis-Token) → Agent /run → policy → subprocess in workspace →
{code, stdout, stderr} → Gemini (marked untrusted_content) → spoken summary
```
Prompt-injection hygiene already exists on the phone side (`untrusted_content` flag + instruction not to obey tool output) — preserve it.
