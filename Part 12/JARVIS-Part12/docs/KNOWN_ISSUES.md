# Known issues, gaps and limits (Part 12.0.0)

## Not verified (could not be done in the build sandbox)
- **The Android app was not compiled and its tests were not run** (no Gradle, Android SDK or network). Android edits were checked only by static scripts (balanced brackets, resource references, existence of called APIs). A compile error is possible; fix it in Android Studio and tell me.
- **The Tkinter windows (Hub and classic) were never displayed** (no Tkinter/display). They are tested against a stub toolkit, which proves the Python logic but not layout or Tk API usage.
- **No platform packages were built**: no APK, no Windows `.exe` (spec + `build_exe.bat` provided, untried), no Linux/macOS bundle.
- **Windows and macOS code paths were not run** (process-tree kill, PowerShell/osascript notifications and speech, `os.startfile`, file-permission semantics). Only Linux was tested. Python 3.12 only.
- OS speech engines (espeak-ng / say / SAPI) and desktop toast notifications were not executed; only their command construction is tested.
- Real Gemini/OpenAI/Anthropic/Firebase services were never contacted: the provider adapters are tested against local servers that speak the same wire formats, and FCM against a fake transport. You must test with your own keys.
- A real Android phone has not been paired with the desktop app.

## Not implemented (requested in the prompt)
Android: HUD 2.0 redesign, multi-provider router, local AI, Memory 2.0, notification center, FCM receiver, Voice Lab, device-pairing client, JSR runtimes other than `declarative-http`, automation upgrades, secure storage for the Gemini key and phone-link token (audit A-02/A-03), WebView flag fix (A-09), plugin SSRF filter (A-10).
Desktop: Voice, Vision, Coding Studio, File Manager, System Monitor, Workflow editor, Security Center, complete Settings pages, system tray, global shortcuts, Document assistant, speech-to-text, wake word, PySide6 (Tkinter was used instead).
Platform: backend service, WASM runtime, any voice-cloning provider, language detection and pronunciation analysis (need models that are not bundled).
Android still contains the Part 11 Girlfriend/Boyfriend/Companion personas. The Part 12 prompt's built-in persona list does not include them, but removing a working Part 11 feature was not requested, so they were left. Decide whether to remove them.

## Behaviour limits to know about
- **JS extensions are defence in depth, not a perfect sandbox.** Layers: Node permission model (no file writes/child processes/workers), a primitives-only membrane with `eval` disabled, per-call timeouts, 64 MB heap, and permission-checked API calls. All escape attempts in the tests were blocked, and OS-level blocking of file/exec/network was verified on Linux using a network namespace. **On Windows/macOS the network block is in-process best effort only.** Install extensions from authors you trust; unsigned ones are labelled.
- Lifecycle hooks: `onLaunch` is invoked by the launcher; `onInstall`/`onUninstall` are supported by the store through a `hook_runner` callback that the desktop app does not wire yet; `onEnable`/`onDisable` are reserved and never called. Manifest fields `capabilities`, `ui`, `runtimeRequirements`, `locales` are accepted but unused.
- Package signatures are verified on desktop; **Android reports signed packages as unsigned** (signatures are not verified there).
- The legacy shared-token protocol stays enabled by default so Part 11 phones keep working. Anyone holding that token can use it; turn it off (`legacy_token_enabled=false`) once all devices use per-device pairing - but there is no Android pairing client yet, so Android phones need it.
- Secret storage: with no OS keyring and no passphrase, API keys live in memory only for the session (the app says so). The keyring backend was not run.
- Voice Lab: syllable rate and rhythm are estimates from the loudness envelope; pitch uses autocorrelation. Non-WAV formats need ffmpeg.
- The desktop notification backend returns "not shown" when the OS tool is missing; the notification is still stored in history.
- Extension `ai.ask` calls go through the router and obey local-only mode, but extension prompts are not marked private.
- Python 3.9-3.11 are untested.
