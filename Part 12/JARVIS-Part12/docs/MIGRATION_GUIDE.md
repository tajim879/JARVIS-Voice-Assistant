# Migrating from Part 11

1. **Android:** install over Part 11. Saved settings migrate: the removed persona becomes Sweet Assistant and the old default user name is replaced by "Tajim". Memories are kept (database version unchanged). Note `allowBackup` is now off, so an Android restore will not bring back app data.
2. **PC Agent:** run Part 12's `desktop/main.py`. It reuses `~/.jarvis_pc_agent` (token and certificate), so a paired Part 11 phone keeps working without re-pairing. The old agent file is still in `android/pc-agent/`.
3. **Plugins:** Part 11 JSON plugins keep working on Android. To use them on desktop or share them: `python scripts/jsr_tool.py migrate <plugins folder> <out>`; install the resulting `.jsr` files. Review the permission and host shown for each; move any plaintext secret to `{{secret:NAME}}`.
4. **Data location:** desktop data lives in `~/.jarvis_part12`. No Part 11 desktop data existed to migrate.
5. **After all phones use per-device pairing** (not available on Android yet) you may set `legacy_token_enabled` to false.
