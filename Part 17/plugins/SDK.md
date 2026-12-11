# JARVIS Plugin SDK (.jva format)

A `.jva` file is one JSON object. Everything except `jva`, `id`, `name` is optional.

```json
{
  "jva": 1,
  "id": "my_plugin",
  "name": "My Plugin",
  "category": "games | coding | tools",
  "description": "one line shown in the store",
  "version": "1",
  "instructions": "Text added to Jarvis's brain while the plugin is installed (chat and voice).",
  "tools": [
    { "name": "weather_city", "description": "...", "method": "GET", "url": "https://example.com/api?q={{city}}",
      "params": { "city": { "type": "string", "description": "City" } }, "required": ["city"] }
  ],
  "html": "<!DOCTYPE html> ... one self-contained file ...",
  "python": "print('runs on the PC after you tap Allow')"
}
```

* **instructions**: behaviour. Examples: a coding mode, a tutor, a game master. Mention tool names (`screen_tap`, ...) to let Jarvis use them.
* **tools**: web tools (HTTPS only). `{{name}}` is replaced by the argument. Non-GET tools ask for confirmation.
* **html**: a game or app. Runs offline in a locked WebView (no network, no files). Use pointer events and a `<meta viewport>`.
* **python**: PC only. Installing a plugin always shows the user what it can do (internet, PC script, offline app, instructions, screen control).
* **version**: change it when you update the file; the Plugin Store then shows **Update**.

Ways to get a plugin: Plugin Store (GitHub folder `plugin-store`), Import file, Sync with PC, or **Build a plugin with AI** (Settings > Plugins).
Other formats are converted automatically: OpenAPI JSON, ChatGPT `ai-plugin.json`, tool lists, `.html`, `.py`, `.md`.
