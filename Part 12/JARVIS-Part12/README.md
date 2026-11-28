# JARVIS Part 12 (v12.0.0)

Upgrade of the original JARVIS Part 11. **The Android app is still the original Kotlin project** (`android/`), with Part 12 changes
applied in place. Python is used only for the desktop PC application, the logic it shares, and the `.jsr` extension tooling.

> **Read `docs/KNOWN_ISSUES.md` first.** Part 12 is partly complete: several requested features are NOT implemented and the
> Android changes could not be compiled in the build sandbox. Nothing here is claimed to work unless `docs/TEST_REPORT.md` says it was run.

## Layout
| Folder | What it is |
|---|---|
| `android/` | The original Part 11 Android project, upgraded in place (12 files changed, 1 added; list in `docs/ANDROID_CHANGES.md`). Build with Gradle/Android Studio. |
| `desktop/` | PC application: classic agent window, the multi-screen **Hub**, hardened agent server, services layer. Entry point `desktop/main.py`. |
| `shared/jarvis_core/` | Desktop-side business logic: AI providers + router, memory, personas, notifications, workflows, voice lab, speech, device pairing. |
| `jsr/` | The `.jsr` extension system: specification, validator, installer, runtimes, launcher, legacy-plugin migration, examples. |
| `extension-sdk/` | Developer kit: TypeScript typings, templates, example packages, Part 11 plugin samples. |
| `scripts/` | `run_tests.py`, `jsr_tool.py` (validate/build/sign/install/migrate), `build_examples.py`, `package_release.py`. |
| `tests/`, `desktop/tests/` | Automated tests (Python). `tests/fake_ai.py` is a test-only fake server; no product code uses it. |
| `docs/` | Roadmap, architecture, spec, SDK, install/build, configuration, test report, known issues, changelog, migration guide, audit reports. |

## Quick start (desktop)
```
pip install -r requirements.txt
python desktop/main.py            # opens the Hub (needs Tkinter; python.org installers include it)
python desktop/main.py --classic  # the small Part 11-style agent window
python desktop/main.py --headless # console mode
python scripts/run_tests.py       # run all Python tests
python scripts/jsr_tool.py validate extension-sdk/examples/hello-js.jsr
```
Android: open `android/` in Android Studio (or `./gradlew :app:assembleDebug` with the Android SDK). See `docs/INSTALL_AND_BUILD.md`.
