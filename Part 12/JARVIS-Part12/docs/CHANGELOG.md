# Changelog

## 12.0.0
**Android (original project, edited in place - not compiled):** persona replaced by Sweet Assistant with automatic migration of saved settings; Room no longer wipes memories on schema change (explicit migrations, schema export); `allowBackup=false`; `.jsr` import for declarative-http extensions; version 12.0.0.
**Desktop PC app (new):** multi-screen Hub; hardened agent (command policy, PC-side approval, stalled-client fix, private-address filter, process-tree kill, owner-only secret files, audit log); per-device pairing with signed requests and scopes.
**Shared logic (new):** hybrid AI router with real adapters (OpenAI, OpenAI-compatible, Anthropic, Gemini, local runtimes), privacy/offline/fallback rules, secure key storage, local model tools; Memory 2.0; Persona Manager; notification center + FCM client; workflow engine; Voice Lab; speech planning and session.
**JSR (new):** `.jsr` format v1, validator, installer with rollback, permissions, signing, four runtimes, launcher with voice-phrase parsing, legacy plugin migration, SDK, CLI, examples.
**Not included:** see `KNOWN_ISSUES.md`.
