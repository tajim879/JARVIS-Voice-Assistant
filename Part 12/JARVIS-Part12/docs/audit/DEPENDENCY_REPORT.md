# JARVIS Part 11 — Dependency, API & Environment Report

Versions are read from the source; **currency of versions (newer releases / CVEs) was not checked — no network in the audit sandbox.**

## 1. Build toolchain
| Item | Value | Note |
|---|---|---|
| Android Gradle Plugin | 8.7.2 | Requires Gradle ≥ 8.9 ✔ |
| Gradle wrapper | 8.9 (`distributionUrl` services.gradle.org) | Wrapper jar present |
| Kotlin / kapt | 2.0.20 | kapt on K2 falls back to K1 mode |
| JDK target | 17 | JDK 17 required on the dev machine |
| compile/target/min SDK | 34 / 34 / 26 | Re-check Play target requirement |
| Repos | google, mavenCentral (+ gradlePluginPortal for plugins) | `FAIL_ON_PROJECT_REPOS` set |

## 2. Android libraries (`app/build.gradle.kts`)
| Library | Version | Used for |
|---|---|---|
| androidx core-ktx / appcompat / constraintlayout / activity-ktx / recyclerview | 1.13.1 / 1.7.0 / 2.1.4 / 1.9.3 / 1.3.2 | UI |
| material | 1.12.0 | UI |
| lifecycle (viewmodel/livedata/runtime) | 2.8.6 | MVVM bits |
| CameraX core/camera2/lifecycle/view | 1.3.4 | Math camera, Jarvis Eyes |
| kotlinx-coroutines-android | 1.8.1 | async |
| okhttp | 4.12.0 | Gemini WS/REST, PhoneLink, plugins |
| gson | 2.10.1 | models (ProGuard rule present) |
| androidx.webkit | 1.12.0 | `WebViewAssetLoader` |
| jna (aar) / vosk-android (aar) | 5.13.0 / 0.3.75 | Offline wake word |
| room runtime/ktx/compiler | 2.6.1 | memory DB |
| security-crypto | **1.1.0-alpha06** | EncryptedSharedPreferences (alpha — A-15) |
| junit | 4.13.2 | tests |

Not present: coroutines-test, Robolectric/AndroidX test, mockk — fine for now, but any Part 12 unit tests touching Android classes will need them.
Import scan: **no code imports a library that is not declared.** Unused declared libs were not analysed.

## 3. PC Agent (Part 11)
| Requirement | Detail |
|---|---|
| Python | 3.9+ (stdlib: http.server, ssl, subprocess, hmac, secrets) |
| Optional | `cryptography` (cert generation); falls back to `openssl` CLI |
| **Missing in ZIP** | `requirements.txt`, PyInstaller spec, CI workflow, the .exe |
| Sandbox facts | Python 3.12.3 ✔, `cryptography` 50.0.2 ✔, **tkinter ✘**, Xvfb ✔, PyInstaller ✘, pip/network ✘ |

## 4. External services & URLs found in source
| Host | Purpose | Credential |
|---|---|---|
| generativelanguage.googleapis.com (REST + Live WS) | Gemini | User API key (Settings) |
| www.googleapis.com (YouTube Data v3) | YouTube search | User YouTube API key (encrypted prefs) |
| html.duckduckgo.com | Web-search fallback | none |
| open.er-api.com | Currency rates | none |
| api.coingecko.com | Crypto prices | none |
| api.open-meteo.com, wttr.in | Weather | none |
| en.wikipedia.org, official-joke-api.appspot.com | Plugin examples | none |
| api.whatsapp.com, t.me, instagram, x.com, youtube, google, github, chatgpt, gemini, flow.google, midjourney, canva, runwayml, pika, lumalabs, klingai, vercel | Deep links / app-launch targets | none |
| appassets.androidplatform.net | WebViewAssetLoader virtual host | none |

Cleartext HTTP is disabled (`network_security_config.xml`, system trust anchors only) ✔.

## 5. Environment configuration
* `local.properties` (sdk.dir) — example provided; ignored by Git ✔.
* Secrets: none hard-coded (regex scan for `AIza…`, `sk-…`, `secret=` found only pref-key *names*) ✔.
* Runtime keys the user must supply: Gemini key (required), YouTube key (optional), PC pairing code (optional).
* No `.env`, no `google-services.json`, no signing keystore in the ZIP (correct).
