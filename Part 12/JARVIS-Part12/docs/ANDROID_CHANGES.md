# Android changes (against the uploaded 11.zip)

## Modified (12)
- `README.md` - Part 12 note: persona bullet reworded
- `app/build.gradle.kts` - version 12.0.0 (code 148); Room schema export
- `app/src/main/AndroidManifest.xml` - allowBackup=false
- `app/src/main/java/com/jarvis/assistant/data/memory/MemoryDatabase.kt` - explicit migrations; no destructive fallback; schema export
- `app/src/main/java/com/jarvis/assistant/data/model/GeminiLiveModels.kt` - Sweet Assistant constant; legacy-value migration (the only remaining legacy literal)
- `app/src/main/java/com/jarvis/assistant/data/preferences/AppPreferences.kt` - persona normalisation; removed persona-specific voice forcing; user-name migration
- `app/src/main/java/com/jarvis/assistant/ui/advanced/AdvancedActivity.kt` - Import .jsr button + permission-review dialog
- `app/src/main/java/com/jarvis/assistant/ui/settings/PersonaActivity.kt` - persona card/ids renamed to Sweet Assistant
- `app/src/main/java/com/jarvis/assistant/util/PromptGenerator.kt` - Sweet Assistant prompt (assistant, not a romantic partner)
- `app/src/main/res/layout/activity_persona.xml` - persona card text/ids
- `app/src/main/res/values/strings_pro.xml` - 5 new strings (English; other languages fall back)
- `settings.gradle.kts` - project name JARVIS-Part-12

## Added (1)
- `app/src/main/java/com/jarvis/assistant/pro/JsrImporter.kt` - Kotlin importer for `.jsr` declarative-http packages (streams the ZIP in memory with limits; installs into `PluginManager`)

**Not compiled.** These edits were checked with static scripts only. See KNOWN_ISSUES.md.