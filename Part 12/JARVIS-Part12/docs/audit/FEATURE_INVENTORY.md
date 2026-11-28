# JARVIS Part 11 — Feature Inventory & Compatibility Matrix

Verification key: **STATIC** = source read, call path traced to a handler · **RUN** = executed in this audit · **UNVERIFIED** = needs device / Gemini / network / build. README claims alone are never counted.
**No feature below is marked "works on device"** — the app could not be built or run in the audit sandbox.

## 1. Feature inventory

| # | Feature (origin) | Key files | Status | Evidence / gaps |
|---|---|---|---|---|
| 1 | Gemini Live voice conversation | `network/GeminiLiveWebSocket.kt` (975 L), `background/JarvisConversationService.kt` (3,526 L), `audio/*` | STATIC wired; UNVERIFIED runtime | Needs user API key + valid model id (A-20). Key sent in URL (A-06). |
| 2 | Wake word / offline Vosk | `audio/VoskModelManager.kt`, `WakeDiagnostics.kt`, assets `model-en-us`, `model-spk` | STATIC; model files present (68 MB + 15 MB) | Model dir names are load-bearing (README). Runtime UNVERIFIED. |
| 3 | Owner voice enrollment | `audio/OwnerVoiceManager.kt`, `ui/voice/VoiceEnrollmentActivity.kt` | STATIC | Uses `model-spk`. |
| 4 | Accessibility automation | `automation/accessibility/JarvisAccessibilityService.kt` (1,972 L), manifest + `accessibility_service_config.xml` | STATIC | Declared with gestures + screenshots. |
| 5 | Screen capture / visual tasks | `vision/ScreenCaptureManager.kt`, `VisualTaskOrchestrator.kt`, `UiGroundingEngine.kt` | STATIC | MediaProjection FG-service type declared. |
| 6 | Agent task engine | `automation/agent/AgentTaskEngine.kt`, `ActionVerifier.kt`, `SerializedActionExecutor.kt` | STATIC; unit test exists but NOT run | 4 `@Test`s. |
| 7 | Phone control, contacts, calls, WhatsApp, YouTube | `automation/phone/*`, `contacts/*`, `whatsapp/*`, `youtube/*`, `util/ContactCaller.kt` | STATIC | YouTube Data API key required. |
| 8 | Memory (Room) | `data/memory/*`, `ui/memory/*` | STATIC | **Destructive-migration risk (A-05).** |
| 9 | Chat history | `data/repository/ChatRepository.kt`, `ui/chat/*` | STATIC | — |
| 10 | Live web research popup (Part 9) | `util/WebSearchEngine.kt`, `ui/popup/AnswerPopupActivity.kt` | STATIC | Uses Gemini + DuckDuckGo HTML fallback. |
| 11 | Notes / to-dos / expenses, notification reader, navigation (Part 9) | `automation/features/*`, `JarvisNotificationListener.kt` | STATIC | Needs notification-listener grant. |
| 12 | Currency tab (Part 8) | `ui/currency/*`, `util/CurrencyRepository.kt` | STATIC | `open.er-api.com`, CoinGecko. |
| 13 | Math tab + voice math (Part 10) | `ui/math/MathActivity.kt`, `util/MathEngine.kt`, `MathSolver.kt` | STATIC | Local engine + Gemini fallback. |
| 14 | Jarvis Eyes (front camera) | `vision/CameraEyes.kt` | STATIC | CameraX 1.3.4. |
| 15 | Quick Settings tile | `background/JarvisTileService.kt` | STATIC | — |
| 16 | Orb / HUD / overlay avatars | `ui/orb/OrbHelper.kt`, `ui/agent/TaskProgressOverlay.kt`, assets `hud`, `orb.html`, `overlay-toys` (18 HTML) | STATIC | WebView flag issue A-09. |
| 17 | Themes, 14 locales + English | `util/ThemeManager.kt`, `res/values-*` | STATIC | Translation coverage partial (A-16). |
| **Part 11 additions** | | | | |
| 18 | Trina mode (Leda voice, persona) | `util/PromptGenerator.kt`, `ui/settings/PersonaActivity.kt` | STATIC | Voice name acceptance by Gemini UNVERIFIED. |
| 19 | Pro: Vision (`look_and_answer`) | `pro/VisionAssistant.kt`, `ProTools.kt:192` | STATIC | — |
| 20 | Pro: Coding agent (workspace + JS sandbox) | `pro/CodeWorkspace.kt` | STATIC | Path-escape guard via canonical paths; sandbox: network blocked, 10 s timeout, file access off. Not run. |
| 21 | Pro: Automation (reminders/timers/scheduled tasks) | `pro/ScheduleSystem.kt`, `BootReceiver` | STATIC | Exact-alarm fallback to inexact implemented. |
| 22 | Pro: Phone Link client | `pro/PhoneLink.kt` | STATIC | TLS fingerprint-pin implemented correctly (leaf-cert SHA-256 compare). |
| 23 | Pro: Security gate | `security/SecurityGate.kt`, `ui/security/ConfirmActivity.kt` | STATIC | STRICT default, 35 s timeout → deny, decisions logged (last 60). |
| 24 | Pro: Offline mode | `pro/OfflineAssistant.kt` | STATIC | Hooked in `JarvisConversationService.kt:3312`. |
| 25 | Pro: Smart planning | `pro/Planner.kt` | STATIC | Gemini JSON plan; fallback line parser. |
| 26 | Pro: Plugin system (JSON tools) | `pro/PluginManager.kt`, `plugins/examples/*.json` | STATIC | HTTPS-only, confirm on non-GET. SSRF gap (A-10). |
| 27 | **JARVIS PC Agent** (Windows .exe / Python) | `pc-agent/jarvis_pc_agent.py` | **RUN**: compiles; path-safety correct (incl. symlink escape); blocklist leaky (A-01). HTTP routes/TLS not exercised in Part 11 form. | **.exe not in ZIP.** No GUI. |

## 2. Phone ↔ PC Agent wire protocol (must stay compatible in Part 12)

| Item | Contract (from `PhoneLink.kt` + agent) |
|---|---|
| Transport | HTTPS, self-signed cert, client pins SHA-256 of leaf cert (hex, `:` stripped, lowercase) |
| Pairing code | `host:port\|token\|sha256hex` (3 parts, token ≥12 chars, fp 64 hex) |
| Auth | Header `X-Jarvis-Token` on every POST (`GET /ping` is open) |
| Routes | `GET /ping`; `POST /info`, `/run {cmd,cwd,timeout}`, `/open {target}`, `/files/list {path}`, `/files/read {path}`, `/files/write {path,content}` |
| Reply | JSON with `ok`; `/run` → `code, stdout (≤8000), stderr (≤4000)`; errors → HTTP 400 `{ok:false,error}`; bad token → 401 |
| Limits | body ≤1 MB, read ≤200 000 chars, timeout clamped 1–120 s, list ≤300 entries |

## 3. Compatibility matrix — what Part 12 may touch

| Area | Safe to extend | Must preserve | Do not change without migration |
|---|---|---|---|
| PC Agent wire protocol | Add new routes/fields | All routes, header, pairing format, reply keys above | Pairing code format |
| `jarvis_pc_agent.py` | Keep as legacy/CLI fallback | Runs standalone | — |
| Android `PhoneLink`/`ProTools` | New tools, new settings | Tool names (`pc_run`, `pc_open`, `pc_files`, `pc_status`, `code_*`, `plugin_*`, `plan_task`, `schedule_*`, `look_and_answer`) | Tool names (Gemini prompt depends on them) |
| Room `jarvis_memory.db` v1 | New tables via migration | `memories` table | Entity columns (**A-05**) |
| SharedPreferences names | New keys | `jarvis_phonelink`, `jarvis_security`, app prefs | Existing key names (migrate, don't rename) |
| Plugins | New plugin fields | JSON schema in `PluginManager.parse` | — |
| Vosk assets | — | `assets/model-en-us`, `assets/model-spk` directory names | Rename |
