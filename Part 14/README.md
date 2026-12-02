# JARVIS Voice Assistant: Part 14 (v5.0.0)

Android voice assistant (Kotlin) + Windows PC Agent. Part 12 keeps everything from Part 11 and adds a multi-AI chat,
a redesigned Math tab, real-time markets, custom personas, a stricter owner-voice lock, two-way PC Control and `.jva` plugins.

> **Part 14 adds** (everything from Part 13 and Part 12 is still here):
>
> | Area | Change |
> |---|---|
> | **Plugin Store** | Settings > Plugins > Plugin Store: lists every plugin file of the GitHub folder `plugin-store` of your repository and installs it in **one tap** (games, coding modes, tools). Push your own files to that folder and they appear. Source can be changed (owner/repo/path). |
> | **Play games with Jarvis** | New tools `screen_tap`, `screen_hold`, `screen_swipe` (coordinates 0-1000 over the whole screen). Share your screen, say "carrom khelbo / chess khelbo"; Jarvis looks at the shared screen and plays ONE move at a time with taps and drags. Needs the JARVIS accessibility service on. Install the *Screen Game Buddy* plugin for the game rules prompt. Accuracy in games like carrom depends on the AI model: expect mistakes. |
> | **Call Assistant fixed + diagnostics** | A watcher service (started while the app is open) now listens for calls itself instead of relying on a background start. New **Diagnostics** card shows each requirement (permissions, watcher, battery optimisation, SMS) and the last steps of every call, so you can see exactly where it stops. New **SMS only** mode (declines the call and texts the caller what you are doing: works on every phone) and an SMS fallback when the caller could not be heard. |
> | **Routines** | Settings > Routines: **silent times** (school, office, sleep, class: silent / vibrate / do-not-disturb, chosen days and hours) and **reminders** (breakfast, lunch, dinner, water every 2 h, medicine, exercise, sleep, or your own). Quick-add presets. Reminders also go to the PC. |
> | **Live Translator** | Settings > Live Translator: pick two of 24 languages; each person taps Speak, Jarvis translates with your AI provider and says it aloud in the other language. "Auto conversation" alternates between the two. |
> | **PC Tools** | Settings > PC Tools: see the **PC screen**, share the **clipboard** both ways, **type** on the PC, press keys, use the phone as a **touchpad**, **send / get files** (up to 50 MB), lock / sleep / shutdown / volume. (Keyboard, mouse and power: Windows.) |
> | **Start without a key** | If JARVIS is started with no API key, the selected persona **speaks** (phone voice tuned to the persona's pitch and speed, in its tone) and tells you to add the key. |
>
> **Limits:** Android 14 does not let the microphone service start from the background after a reboot: open JARVIS once after restarting the phone. Everything above was written without an Android SDK and is **not compiled or tested on a phone**.

> **Part 13 adds** (on top of everything in Part 12, listed below):
>
> | Area | Change |
> |---|---|
> | Voice persona | After analysing a real voice, Jarvis's speech is **pitch- and speed-tuned live** towards that voice (on top of choosing the closest built-in voice). Timbre cannot be cloned. |
> | Understanding | Jarvis takes the **closest sensible meaning** of mis-heard / half-said words ("AIs" -> "eyes") instead of saying "I did not understand". Contacts already used fuzzy matching. |
> | Owner voice | Part 12 lock kept: music/songs/other voices are rejected before matching and nothing is answered unless the owner is verified. |
> | Plugins | **Any plugin type**: .jva, JARVIS tool JSON, **OpenAPI JSON**, ChatGPT `ai-plugin.json`, OpenAI/Claude/Gemini/MCP tool lists (as knowledge), `.html` games, `.py/.js/.bat/.ps1/.sh` PC scripts, `.md/.txt` instructions. All are converted to .jva. |
> | **Call Assistant** | Settings > Call Assistant: (1) the **question** the current persona asks the caller, (2) **favorite numbers** (from contacts) that always ring you, (3) **"Now I am ..."** options (sleep, eat, play ... add your own). With one selected, Jarvis answers other callers, asks the question, listens, tells the caller in **the caller's language** what you are doing and sends you the **reason** as a notification (phone + PC) and in the call log. Tap the selected option again to unselect; with none selected every call rings you. A Test button runs the flow without a call. |
> | Widget | Resizable home-screen widget "Now I am ..." (up to 8 options, tap to select / unselect). |
> | Push | Chat replies, PC questions and handled calls are pushed to **phone and PC**. |
> | Math | Every solved problem is saved with **date and time** (and a thumbnail of the picture): Math > History. |
> | PC window | New phone-style UI: bottom tabs Home / Chat / Status / Plugins / Settings, themed cards, toast notifications, "Now I am" options synced with the phone. |
>
> **Call Assistant limits (please read):** Android does not let normal apps talk *into* a phone call. Jarvis answers the call, turns the speaker on and speaks through it, and listens with the microphone.
> On many phones the microphone is blocked during a call or the caller is faint, in which case Jarvis cannot hear the reason and says so in the notification. It needs the permissions phone state, call log, answer calls and microphone,
> and works best with battery optimisation off for JARVIS. It speaks with Gemini text-to-speech (needs a Gemini key) and falls back to the phone's own voice. Behaviour differs between phone brands: use **Test the call flow** first.

> **Build status:** the Part 12 code was written without an Android SDK, so it has **not been compiled or run on a device**.
> The PC Agent (Python) was tested here. Build the APK first (`./gradlew :app:assembleDebug`) and report compile errors if any.

## What was new in Part 12

| Area | Change |
|---|---|
| Jarvis Eyes | On by default, **no button**. Front or back camera; say "back camera dekho" and Jarvis switches (`set_eyes` tool). |
| Multi-AI | **Settings > AI Providers**: ChatGPT (OpenAI), Gemini, Claude (Anthropic), OpenRouter or any OpenAI-compatible server (Groq, DeepSeek, Mistral, Ollama ...). Your own key and any model name. Used by chat, math, web research and PC questions. The live voice call still uses Gemini Live. |
| Setup helper | Jarvis reads a map of its own app + your live setup state (keys, permissions, PC, persona, voice lock) and tells you exactly what is missing and where to tap. |
| Chat | Full ChatGPT-style answers: markdown, headings, lists and **fenced code blocks with a Copy button**. The mode chips (Jarvis/Code) are gone. **+** works: gallery photo, take a photo, or a text/code file. Replies arrive as a **push notification** when the app is in the background. |
| Math | One text box + **+** (gallery / camera). Type only, picture only, or both. All topic selectors removed. Uses the active AI provider. |
| Currency | Top ~750 coins (CoinGecko) with **real-time exchange prices for every traded coin** (refresh every 15 s), plus every ISO currency and metals. Free fiat feeds update daily, crypto is live. |
| Personas | Trina removed. Up to **2 custom personas**: record a real voice (pitch, pace, volume and expressiveness are measured on the phone and mapped to the closest Gemini voice and style) or choose the tone by hand: sweet, romantic, angry, careful, calm, playful. |
| Owner voice | Stricter thresholds, a **speech gate that rejects songs/music/steady noise**, the averaged owner profile must match too, and long audio is checked in two halves. |
| Settings | **Pro Capabilities removed.** New rows: AI Providers, PC Control, Plugins (.jva). |
| PC Control | The PC Agent window shows a **6-digit code**. Type it in the app: the phone finds the PC on the Wi-Fi by itself (no IP, no long token). Both sides auto-start and stay in the background. Phone -> PC: run commands, files, open apps, plugins. PC -> phone: send messages, **ask Jarvis from the PC**, answers come back. |
| Plugins | Only **`.jva`** files. They can add instructions (e.g. a high-level coding mode), HTTPS voice tools, offline games/apps (`html`) and PC scripts (`python`). Plug in automatically; phone <-> PC sync. Samples: `plugins/jva/`. |
| Loading screen | Themed loading overlay that matches the app UI. |

## Honest limits

* A voice **cannot be cloned**. Voice analysis picks the closest built-in Gemini voice and writes a style note.
* "Voice recognition for any word" is done by the Gemini Live model; this project cannot make it better than that model.
* Owner-voice matching is a convenience lock, **not a security product**: a good recording of the owner can still fool it.
* Free fiat exchange-rate feeds are updated daily, not tick by tick.
* ChatGPT / Claude / OpenRouter work for text, pictures, math and research. Live voice and Eyes streaming need a Gemini key.

## Build the Android app

```bash
./gradlew :app:assembleDebug        # APK in app/build/outputs/apk/debug/
```
Requirements: Android Studio / SDK 34, JDK 17. The release build type uses debug signing; use your own keystore before publishing.

## PC Agent (Windows exe)

```bat
cd pc-agent
build_exe.bat                       REM creates dist\JARVIS-PC-Agent.exe (needs Python 3.10+)
```
Run the exe: a window shows the 6-digit code, an auto-start switch and a box to message / ask the phone.
Console mode: `python jarvis_pc_agent.py --no-gui`. Details: `pc-agent/README.md`.

Security: HTTPS with a self-signed certificate pinned by the phone; the discovery reply carries only a fingerprint and an HMAC proof of the code;
5 wrong codes lock pairing for 5 minutes; dangerous shell commands need Allow on the phone; files are limited to the workspace folder.

## Push this folder to GitHub (Termux)

```bash
./push_part12.sh        # Windows: push_part12.bat
```
