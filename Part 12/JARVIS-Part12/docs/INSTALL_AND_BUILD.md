# Install and build

## Desktop (Windows / Linux / macOS)
1. Python 3.9+ with Tkinter (python.org installers include it; Debian/Ubuntu: `sudo apt install python3-tk`).
2. `pip install -r requirements.txt`
3. Optional: Node.js 20+ (JS extensions), ffmpeg (non-WAV audio), espeak-ng (Linux speech), `pip install keyring`.
4. `python desktop/main.py` (Hub). First start creates `~/.jarvis_pc_agent` (certificate + token, same as Part 11) and `~/.jarvis_part12` (your data).
5. PC Agent tab > Start. Part 11 phones: use the pairing code from `python desktop/main.py --classic`. New devices: Devices tab > Start pairing.
6. Add an AI provider: AI Providers > Add provider (key stored via keyring/encrypted file/environment). For local AI run Ollama/LM Studio/llama.cpp and add a "local-openai" provider (`http://127.0.0.1:11434/v1`).
**Windows .exe** (untried here): `cd desktop && build_exe.bat` (needs `pip install pyinstaller`).

## Android
Open `android/` in Android Studio (JDK 17, Android SDK 34) and build, or `./gradlew :app:assembleDebug`. Create `local.properties` with `sdk.dir=...` (see `local.properties.example`). The first build resolves Gradle dependencies from the network. **Part 12 Android edits have not been compiled** - if the build fails, the error will be in `JsrImporter.kt`, `AdvancedActivity.kt` or the persona files; report it. For release builds configure real signing (the Part 11 release build is debug-signed; minification is off).

## Tests
`python scripts/run_tests.py` (Python only). Android tests are not run by it. Details and results: `docs/TEST_REPORT.md`.
