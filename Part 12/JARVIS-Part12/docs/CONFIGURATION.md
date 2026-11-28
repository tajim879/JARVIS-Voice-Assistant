# Configuration examples

Data folders: agent `~/.jarvis_pc_agent/` (`config.json`, `cert.pem`, `key.pem`, `audit.log`), app `~/.jarvis_part12/` (override with `JARVIS_HOME`). Secrets are never written to these JSON files.

**Agent `config.json`** (owner-only permissions; extra keys are ignored by the Part 11 agent)
```json
{"token": "<generated>", "port": 8765, "root": "~/JarvisWorkspace", "confirm_mode": "ask", "bind": "lan",
 "private_only": true, "unsafe": false, "approval_timeout": 30, "legacy_token_enabled": true, "version": 2}
```
`confirm_mode`: `ask` = risky commands need approval on this PC; `allow` = the phone's prompt is enough. `bind`: `lan`, `all` or an IP.

**`providers.json`** (managed by AI Providers; keys referenced by name only)
```json
[{"id":"claude","name":"Claude","kind":"anthropic","models":["<model id>"],"default_model":"<model id>","api_key_ref":"provider-claude","cost_tier":3,"priority":80},
 {"id":"local","name":"Ollama","kind":"local-openai","endpoint":"http://127.0.0.1:11434/v1","default_model":"llama3:8b","cost_tier":0,"priority":40}]
```
Kinds: `openai`, `anthropic`, `gemini`, `openai-compatible` (needs `endpoint`), `local-openai`. Cloud endpoints must be https. Model ids are whatever your provider currently offers; none are hard-coded.

**Environment keys** (read-only, most secure for servers): `JARVIS_KEY_PROVIDER_CLAUDE=...` (name upper-cased, `-`/`.` -> `_`).
**`router.json`**: `{"default_provider":"claude","fallback":true,"local_only":false,"cost_preference":"balanced","task_preferences":{"code":"claude"},"health_ttl":60}`
**Remote push (optional):** download a Firebase *service-account* JSON from your own Firebase project and load it with `jarvis_core.fcm.load_service_account(path)`; devices must register their own FCM tokens. Not wired into the Hub UI yet. Local notifications need no setup.
