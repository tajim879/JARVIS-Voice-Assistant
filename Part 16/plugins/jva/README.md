# .jva plugin files

A `.jva` file is a small JSON package that plugs into JARVIS automatically (phone app and PC agent).

```json
{
  "jva": 1,
  "id": "my_plugin",                 // a-z 0-9 _ -
  "name": "My Plugin",
  "category": "games | coding | tools",
  "description": "what it does",
  "instructions": "text added to Jarvis's brain while the plugin is installed",
  "tools": [ { "name": "weather_city", "description": "...", "method": "GET", "url": "https://...{{city}}", "params": {}, "required": [] } ],
  "html": "<!DOCTYPE html>...",     // a self-contained game/app (runs offline on the phone and in the PC browser)
  "python": "print('hi')"            // PC only: runs in the PC workspace after you tap Allow
}
```

* Phone: Settings > Plugins > **Import .jva** (or **Sync with PC**).
* PC: drop the file into `<workspace>/plugins/` (default `~/JarvisWorkspace/plugins`). It is loaded automatically.
* `instructions` are added to chat and voice. `tools` become voice tools (HTTPS only). `html` is opened with **Play**.
