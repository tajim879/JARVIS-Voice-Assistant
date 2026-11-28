# JSR - JARVIS System Runtime Package, format version 1

`.jsr` is a ZIP archive with a manifest. Implemented by `jsr/jarvis_jsr/` (desktop, full) and `JsrImporter.kt` (Android, `declarative-http` only).
Tools: `python scripts/jsr_tool.py validate|build|install|migrate`. The old `.jex` name is not used.

## 1. Package layout
```
my-extension.jsr
├── manifest.json          required
├── integrity.json         recommended: SHA-256 of every other file
├── signature.json         optional: Ed25519 signature of integrity.json
├── icon.png               optional (png/jpg/webp/svg)
├── ui/  scripts/  workflows/  assets/  models/  data/  locales/  README.md ...   any approved file types
```
Paths: `/`-separated, no `..`, no leading `/`, no backslash, no drive letters, <= 200 chars, depth <= 12, unique case-insensitively.

## 2. Manifest fields
| Field | Required | Rules |
|---|---|---|
| `formatVersion` | no (1) | must be 1 |
| `id` | yes | reverse-DNS, `^[a-z0-9]+(\.[a-z0-9][a-z0-9-]*)+$`, e.g. `com.example.weather` |
| `name`, `description`, `author` | yes | name <= 60, description <= 500, author <= 100 |
| `version` | yes | semantic version `1.2.3` |
| `minJarvisVersion` | no (12.0.0) | install is refused if newer than the running JARVIS |
| `platforms` | yes | subset of `android`, `windows`, `linux`, `macos` |
| `category` | yes | productivity, utilities, ai, media, devices, developer, education, automation, other |
| `entry` | yes | `{"runtime": ..., "file": ...}` (`file` not needed for `resource`) |
| `permissions` | no | list of `{"id", "reason", "optional"?}`; the reason (>= 5 chars) is shown to the user |
| `network.hosts` | with `network.http` | literal domain names, `*.example.com` allowed; no IP addresses |
| `tools` | no | AI tool declarations: `{name [a-z][a-z0-9_]{1,31}, description, parameters, required}` |
| `voiceCommands` | no | <= 10 phrases, <= 80 chars; used by the launcher |
| `hooks` | js-sandbox only | `onLaunch` (called by the launcher), `onInstall`/`onUninstall` (need a host `hook_runner`; not wired in the desktop app yet), `onEnable`/`onDisable` (reserved, never called) |
| `dependencies` | no | `[{"id","version": ">=1.0.0" | "^1.2.0" | "1.2.3" | "*"}]`, enforced at install and uninstall |
| `icon` | no | image path inside the package |
| `capabilities`, `ui`, `runtimeRequirements`, `locales`, `homepage`, `license` | no | accepted, currently unused |
Unknown fields produce a warning. Any error blocks installation.

## 3. Runtimes
| Runtime | Entry file | Desktop | Android |
|---|---|---|---|
| `js-sandbox` | `.js` | yes (needs Node 20+) | no |
| `html-ui` | `.html` | yes (served on 127.0.0.1, strict CSP, token + cookie + origin checks, DNS-rebinding guard) | no |
| `workflow` | `.json` | yes (JSON workflow engine) | no |
| `declarative-http` | `.json` | yes | yes (via the existing plugin manager) |
| `resource` | - | yes (nothing executes) | no |
| `wasm` | `.wasm` | **not available** (installable, cannot launch) | no |
Bundling a file never makes it executable. `.py` is stored as inert data. Executable/installer types are rejected by extension **and** by content signature (MZ, ELF, Mach-O, Java class, DEX), even when renamed.

## 4. Approved file types
js, mjs, html, htm, css, json, xml, txt, md, csv, yaml, yml, toml, png, jpg, jpeg, svg, webp, gif, ico, wav, mp3, ogg, flac, m4a, aac, mp4, webm, pdf, ttf, otf, woff, woff2, wasm, py (inert), gguf, onnx, tflite, safetensors, bin/dat (only under `assets/`, `models/`, `data/`).
Forbidden: exe, dll, so, dylib, jar, apk, aab, msi, bat, cmd, sh, ps1, vbs, scr, com, lnk, app, dmg, pkg, deb, rpm, class, pyc, pyd, dex and similar.

## 5. Limits (inspection never extracts)
Package <= 100 MB; <= 2000 entries; <= 200 MB uncompressed in total; <= 50 MB per file; compression ratio <= 100x for files over 1 MB (zip-bomb guard); manifest <= 256 KB; encrypted entries and symlinks are rejected. (Android importer: 25 MB total, 5 MB per file, in memory.)

## 6. Integrity, signing, trust
`integrity.json`: `{"algorithm":"sha256","files":{"path":"hex",...}}` listing **every** file except `integrity.json` and `signature.json`. Missing, extra or changed files fail validation.
`signature.json`: `{"algorithm":"ed25519","publicKey":"<b64 raw 32 bytes>","signature":"<b64 over the exact bytes of integrity.json>"}`.
Trust states: `trusted-signer` (fingerprint = SHA-256 of the public key is in the user's trust list), `untrusted-signer`, `unsigned`. A valid signature proves the file is unchanged and who holds the key - **not** that the author is trustworthy.

## 7. Installation
inspect -> compatibility (min version, platform, runtime available, dependencies) -> permission review (user chooses what to grant; cannot grant what was not requested) -> extract to a staging folder with per-file hash check, modes 0644 -> atomic move into `extensions/<id>/<version>/` -> registry update. Any failure rolls back everything (the previous version stays). Updates keep the previous version for `rollback`; downgrades need an explicit flag. Uninstall is refused while another extension depends on it. `verify` re-hashes installed files; the launcher refuses to run a modified installation.

## 8. Permissions
| Permission | Risk | Meaning |
|---|---|---|
| `ai.ask` | medium | send prompts to the configured AI provider (may leave the device if cloud) |
| `ui.show` | low | show its own window |
| `notification.send` | low | send notifications |
| `voice.speak` | low | speak text |
| `memory.read` / `memory.write` | low | its own private memory space |
| `memory.user.read` / `memory.user.write` | high | search / add to the user's personal memories (never returns sensitive entries) |
| `device.info` | low | OS, release, architecture |
| `workflow.run` | medium | start workflows |
| `files.select` | medium | ask the user to pick files, then read only those |
| `events.subscribe` | low | `jarvis.*` system events and `ext.<own id>.*` events |
| `network.http` | high | HTTPS to the declared hosts only; private/loopback/link-local addresses blocked; redirects re-checked; non-GET asks the user |
`storage.get/set` (own 1 MB store) needs no permission. Permissions can be revoked at any time and take effect on the next call.

## 9. API (see `extension-sdk/javascript/jarvis.d.ts`)
`jarvis.ai.ask`, `ui.show`, `notification.send`, `voice.speak`, `memory.read/write`, `device.getInfo`, `workflow.start`, `files.select/read`, `events.on/emit`, `storage.get/set`, `network.fetch`.
Errors: `permission_denied`, `capability_unavailable` (the backend is not wired on this device - never a fake success), `bad_request`.
`workflow.start` from an extension currently always refuses: running a workflow needs the user's permission review in the Automation screen.

## 10. Security model and honest limits
JS extensions run in a separate Node process: Node permission model (read-only access to the extension folder, no writes, no child processes/workers/native addons), a vm context with `eval`/`Function` disabled that only receives primitive-string bridge functions, 64 MB heap, 5 s limit on synchronous code, per-call timeout, crash isolation. On Linux the process also runs in an empty network namespace when available. **This is defence in depth, not a perfect sandbox; on Windows/macOS network blocking is in-process best effort.** Treat unsigned extensions accordingly.

## 11. Legacy Part 11 plugins
`python scripts/jsr_tool.py migrate <plugins dir> <out dir>` converts each JSON plugin to a `declarative-http` `.jsr` (id `legacy.<name>`, one `network.http` permission for the plugin's host, plaintext secrets flagged). Plugins with IP-address hosts or placeholders in the host cannot be migrated and are reported. Originals are never modified.
