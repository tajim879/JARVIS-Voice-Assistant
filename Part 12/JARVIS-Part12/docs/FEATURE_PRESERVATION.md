# Part 11 feature preservation

Method: the Android project in `android/` was compared byte-for-byte with the uploaded `11.zip` (374 files). **12 files changed, 1 file added, 0 removed.**
Everything else - including all Vosk models, layouts, automation, vision, YouTube, WhatsApp, currency, math, overlays - is identical.

| Part 11 feature | Status in Part 12 | Evidence |
|---|---|---|
| Gemini Live voice, wake word, owner voice | Untouched | files identical |
| Accessibility automation, screen capture, agent engine | Untouched | files identical |
| Memory (Room) | Behaviour preserved; destructive-migration fallback removed so saved memories can no longer be wiped by a schema bump | `MemoryDatabase.kt` diff |
| Personas | Part 11 personas kept except the removed one, which is migrated to Sweet Assistant; saved settings migrate automatically | `GeminiLiveModels.kt`, `AppPreferences.kt`, `PromptGenerator.kt`, `PersonaActivity.kt`, `activity_persona.xml` |
| Pro tools, SecurityGate, PhoneLink, scheduler, offline mode, planner | Untouched | files identical |
| JSON plugins | Still work; plus `.jsr` (declarative-http) import feeding the same plugin manager | `JsrImporter.kt`, `AdvancedActivity.kt` |
| PC Agent (Part 11 protocol) | Original `android/pc-agent/jarvis_pc_agent.py` untouched; the desktop app is wire-compatible (tested with a client mimicking `PhoneLink.kt`) and reuses the same token and certificate | `desktop/tests/` |
| Backups | **Behaviour change:** `allowBackup` is now false (secrets were in plain preferences). Cloud/adb backup of app data no longer happens | `AndroidManifest.xml` |

## Intentional changes to the Android project
See `docs/ANDROID_CHANGES.md` for the exact file list.
