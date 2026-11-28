# JARVIS Part 11 — Technical Audit Report

Audit date: 2026-11-25 · Source: `11.zip` (extracted to a scratch copy; the original ZIP was not modified)
Scope: 376 files · 103 Kotlin files (27,901 lines) · 187 XML · 22 HTML · 1 Python agent (333 lines) · 1 JS lib · 4 plugin JSON examples · Vosk models (~83 MB)

## 0. How things were verified (read this first)

| Level | Meaning | What was covered |
|---|---|---|
| **RUN** | Executed in this audit | PC Agent: compiles, path-safety, command blocklist (21 probes) |
| **STATIC** | Source read and call-path traced | Pro modules, SecurityGate, PhoneLink, PluginManager, manifest, Gradle, resources |
| **SCRIPT** | Automated cross-check | Resource refs, internal imports, ViewBinding names, manifest class names |
| **NOT VERIFIED** | Could not be checked here | Android compile, unit tests, any runtime behaviour on a device, Gemini API calls, model-id validity |

**No Gradle, Kotlin compiler, Android SDK or network access exists in the audit sandbox, so the Android app was NOT compiled and the 4 unit tests were NOT executed.** Nothing below claims a build passes. The README was treated as a claim, not evidence.

## 1. Executive summary

* Structure is coherent: no missing manifest classes, no unresolved internal imports, no missing `R.*` resources (the 6 apparent misses are `android.R.*` framework references), all ViewBinding classes map to real layouts.
* Part 11's new surface (`pro/`, `security/`, `pc-agent/`, plugin system) is wired end to end by static trace: `FeatureTools` → `ProTools`/`PluginManager` → `SecurityGate` → `PhoneLink` → PC agent.
* **Highest-risk findings:** (0) A single idle TCP client can freeze the PC agent (A-21, reproduced); (1) PC agent command blocklist is easy to bypass (14 of 21 probes not blocked — 12 hostile, 1 benign, 1 meaningless — incl. `rm -fr /`); (2) Gemini API key and Phone-Link token are stored in plain SharedPreferences while `allowBackup=true`; (3) Room DB uses `fallbackToDestructiveMigration()` — any schema bump in Part 12 silently wipes user memories; (4) API keys travel in URL query strings.
* **Missing from the ZIP:** `JARVIS-PC-Agent.exe`, any PyInstaller spec / CI workflow (README tells users to download from "Releases/Actions"), `requirements.txt`, the three `voice-issue-0N.mp4` videos the docs index lists, androidTest sources, and any real release keystore (expected).
* Documentation drift: README header says v1.8.7 / code 143; Gradle says 2.0.0 / 147; `rootProject.name` is still `JARVIS-Part-11`.

## 2. Findings (ID · severity · path · problem · fix)

| ID | Sev | Path | Problem | Recommended fix |
|---|---|---|---|---|
| A-01 | High | `pc-agent/jarvis_pc_agent.py:47-51` | Regex blocklist bypassed by flag reordering (`rm -fr /`, `rm -r -f /`), pipes to shell (`curl … \| sh`), `Remove-Item … -Recurse` without a drive path, `del /f /s /q C:\Users`, encoding tricks. 14/21 probes not blocked, 12 of them hostile (RUN). | Tokenise + normalise; deny-by-default categories; PC-side confirmation for anything not allow-listed. A blocklist can never be the only control. |
| A-02 | High | `AppPreferences.kt:11,23` | Gemini API key in plain `MODE_PRIVATE` SharedPreferences. | Move to `EncryptedSharedPreferences` (already used for YouTube key) with a one-time migration. |
| A-03 | High | `pro/PhoneLink.kt:30-48` | Pairing token + fingerprint in plain prefs (`jarvis_phonelink`). Token = full remote shell on the PC. | Encrypted prefs / Keystore-wrapped. |
| A-04 | High | `AndroidManifest.xml` `allowBackup="true"` | Plain prefs above are included in adb / cloud backup. | `allowBackup=false` or `dataExtractionRules`/`fullBackupContent` excluding `jarvis_*` prefs. |
| A-05 | High | `data/memory/MemoryDatabase.kt:8,26` | `version=1`, `exportSchema=false`, `fallbackToDestructiveMigration()`. Any entity change deletes all user memories. | Enable schema export, write explicit `Migration`s, drop the destructive fallback (or restrict to downgrade only). **Must be fixed before any Part 12 schema change.** |
| A-06 | Med | `GeminiLiveWebSocket.kt:81`, `ApiConnectionActivity.kt:114`, `YouTubeApiClient.kt:53`, `YouTubeAutomationManager.kt:154` | API key in URL query → appears in proxies/logs/crash reports. | Header `x-goog-api-key` (already done in `GeminiRest.kt:102,147`). For the Live WebSocket confirm the endpoint accepts a header before changing; otherwise redact from logs. |
| A-07 | Med | `pc-agent/…py:313` | Binds `0.0.0.0`; README says "local network only" but nothing enforces it (public Wi-Fi, VPN adapters). | Bind to the chosen LAN interface and reject non-private source IPs. |
| A-08 | Med | `pc-agent/…py:62-71,98` | `config.json` (token) and `key.pem` written with default permissions. | `chmod 600` / Windows ACL; keep the key out of world-readable dirs. |
| A-09 | Med | `OrbHelper.kt:52`, `HomeFragment.kt:163` | `allowUniversalAccessFromFileURLs = true` on WebViews that also expose `addJavascriptInterface`. Safe only while no remote content loads there. | Replace with `WebViewAssetLoader` (already used in `TaskProgressOverlay.kt`); drop the flag. |
| A-10 | Med | `pro/PluginManager.kt` | HTTPS-only but no host restrictions → plugin can target LAN/private addresses (SSRF-style). Plugin header secrets stored plaintext in `files/plugins/*.json`. Non-GET and `confirm` plugins do ask first (good). | Block RFC1918/loopback/link-local hosts after DNS resolution; store secrets encrypted. |
| A-11 | Med | `pro/SecurityGate.kt` NORMAL level | In NORMAL, non-destructive PC commands and PC file writes are auto-allowed; the only remaining control is the regex in A-01. | Keep STRICT default (it is); fix A-01 before relying on NORMAL. |
| A-12 | Med | `app/build.gradle.kts` | Release build: `isMinifyEnabled=false`, signed with the **debug** key. | Real signing config via protected properties; enable R8 and verify the ProGuard rules (Room/Vosk/JNA/Gson rules exist). |
| A-13 | Med | `AndroidManifest.xml` | `QUERY_ALL_PACKAGES`, `WRITE_SETTINGS`, `SYSTEM_ALERT_WINDOW`, `SCHEDULE_EXACT_ALARM` — store-policy sensitive. Several UI activities `exported="true"` with no intent filter (Settings, Memory, Persona, etc.). | Set `exported=false` where not launched externally; justify or narrow the permissions. |
| A-14 | Low | `YouTubePreferences.kt:31` | Encrypted prefs silently fall back to plain prefs on failure. | Fail closed or warn the user. |
| A-15 | Low | `build.gradle`: `security-crypto:1.1.0-alpha06` | Alpha dependency for secrets handling. | Pin to a stable release if available at upgrade time (verify; not checked here). |
| A-16 | Low | `values-*` | 13 of 14 locales translate only 49/155 string names (only `bn` has `strings_pro.xml`; 109/155). Missing strings fall back to English — no build error, but the "15 UI languages" claim is only partly true for Part 11 screens. | Add `strings_pro.xml` per locale or reword the claim. |
| A-17 | Low | `README.md`, `settings.gradle.kts` | Version/name drift (see §1). | Update in Part 12. |
| A-18 | Info | `pc-agent/…py:195` | `/ping` is unauthenticated (returns agent name + version). Intentional for pairing tests; low impact. | Keep, or return minimal body. |
| A-19 | Info | `pc-agent/…py:240` | `subprocess.run(shell=True, timeout=…)` kills the shell but may leave child processes running after timeout. | Use process groups / `taskkill /T`. |
| A-20 | Info | Gemini model ids (`gemini-3.8-live`, `gemini-3.1-flash-agent`, `gemini-3.5-flash-lite`, …) | Cannot be validated offline; README says retired ids are skipped at runtime. | Validate against the live model list during Part 12 QA. |
| A-21 | High | `pc-agent/jarvis_pc_agent.py:314-316` | **Availability bug (RUN-verified):** TLS is wrapped on the *listening* socket with handshake-on-accept, so the handshake runs inside the single accept loop. One client that opens TCP and sends nothing froze the agent: a `/ping` timed out after 6 s until that client disconnected. Any device on the Wi-Fi can deny service to the phone. | `do_handshake_on_connect=False`, handshake in the worker thread, per-connection socket timeout. |

## 3. Build-problem check
* Gradle: AGP 8.7.2 + Kotlin 2.0.20 + wrapper 8.9 are mutually compatible by version. kapt is used for Room under Kotlin 2.x (works, falls back to K1 kapt — slower builds). *Not compiled.*
* `compileSdk/targetSdk 34`: verify against the current Play target-API requirement before publishing.
* No `androidTest`, no coroutine-test / Robolectric dependencies. Only `junit:4.13.2`. The one test class (`AgentTaskEngineTest`, 4 `@Test`) targets pure-logic `AgentTaskEngine`; whether it runs on the JVM without Android stubs was **not verified**.
* Missing dependencies for the Part 11 code paths: none found by import scan. Missing files: see §1.

## 4. Test inventory
| Test | Location | Status |
|---|---|---|
| `AgentTaskEngineTest` (4 tests: Instagram plan ordering, completion evidence, Spotify step progress, +1) | `app/src/test/…/automation/agent/` | Present, **not executed** |
| PC agent tests | — | **None exist** |
| Instrumented / UI tests | — | **None exist** |
