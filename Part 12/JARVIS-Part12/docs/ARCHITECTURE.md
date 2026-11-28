# Architecture (as built)

```
JARVIS-Part12/
├── android/                    ORIGINAL Part 11 Kotlin app (single :app module), upgraded in place
│   ├── app/src/main/java/com/jarvis/assistant/{ui,background,network,audio,automation,vision,data,pro,security,util}
│   │   └── pro/JsrImporter.kt  NEW: .jsr (declarative-http) import -> existing PluginManager
│   └── pc-agent/               ORIGINAL Part 11 console agent (kept; superseded by desktop/)
├── desktop/                    PC application (Python)
│   ├── main.py                 entry: Hub (default) | --classic | --headless
│   └── jarvis_desktop/
│       ├── server.py           HTTPS agent: Part 11 routes + authenticated /v2 device routes
│       ├── policy.py           command policy: allow / confirm / deny
│       ├── config.py audit.py controller.py   settings+certificate, audit log, approvals
│       ├── services.py         wires everything below (GUI-free, tested)
│       ├── hub.py              multi-screen Tk window over services
│       └── gui.py              classic agent window
├── shared/jarvis_core/         desktop-side logic (no GUI)
│   ├── ai/{providers,router,keystore,local,transport}.py     REAL provider system
│   ├── memory.py conversations.py personas.py notifications.py fcm.py
│   ├── workflow.py voicelab.py speech.py devices.py
├── jsr/jarvis_jsr/             spec constants, validator, builder, store (installer), host API, runtimes, launcher, legacy migration
├── extension-sdk/  scripts/  docs/  tests/
```
## Boundaries
- **Android stays Kotlin.** No Python runs on the phone. The desktop and phone talk over HTTPS: the Part 11 shared-token routes (unchanged) and the new `/v2` per-device routes.
- `tests/fake_ai.py` is a test-only fake model server (OpenAI/Anthropic/Gemini/Ollama wire formats). Product code never imports it; the app uses `shared/jarvis_core/ai/*` against real endpoints you configure.
- `desktop/` depends on `shared/` and `jsr/`; `shared/` depends on nothing in `desktop/`; `jsr/` uses `shared/jarvis_core/workflow.py` only.

## Request flow: AI chat (desktop)
persona prompt (+ non-removable safety footer) -> memory context chosen by privacy rule -> router picks provider (preference, task, capability, health, privacy, offline, cost) -> adapter -> history + usage.
**Privacy rule (tested):** memory with sensitive entries or in private mode is excluded whenever *any* candidate provider is cloud-capable; private conversations and local-only mode route to local providers only; with no local provider the request fails with an explanation instead of going to the cloud.

## Security controls
| Area | Control |
|---|---|
| PC agent commands | token-based policy (deny/confirm/allow), approval on the PC for risky commands, process-tree kill on timeout |
| Agent network | TLS handshake in worker thread (idle-client freeze fixed), private-address clients only, per-IP lockout, audit log |
| Devices | per-device Ed25519 keys, one-time code + on-screen approval, signed requests (60 s window, replay cache), scopes (`run_command` never default), instant removal |
| Extensions | validation, integrity, optional signatures, permission prompts, runtime isolation, path/size/zip-bomb/executable checks, rollback, integrity re-check before launch |
| Secrets | keyring / passphrase-encrypted file / environment; never in config files or packages |
| Memory | sensitive-content refusal, private mode, enable/disable, encrypted backup |
Audit findings and their status: `docs/audit/` (A-01 ... A-21).
