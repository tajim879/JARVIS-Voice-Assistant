# JARVIS Voice Assistant: Part 18 (v9.0.0)

Android voice assistant (Kotlin) + Windows PC Agent. Part 12 keeps everything from Part 11 and adds a multi-AI chat,
a redesigned Math tab, real-time markets, custom personas, a stricter owner-voice lock, two-way PC Control and `.jva` plugins.

> **Part 18 adds** (everything from Parts 12-17 is still here):
>
> | Area | Change |
> |---|---|
> | **Voice Match is fast on weak phones** | The slow parts (speech check and voice-profile maths) no longer run on the screen thread, the screen is updated about 7 times a second instead of 20 with much lighter work, the speech check is about 4x cheaper, and phones with little memory or few CPU cores get a shorter setup (3 phrases). |
> | **Chat is a full AI** | Ask for anything and the chat does it with the provider you set in Settings > AI Providers: text, code (Copy button), **pictures**, **picture editing**, and **real files**. |
> | **Pictures in the history** | Pictures you attach and pictures Jarvis makes are stored in the app and shown in the chat history. Tap one for the full screen viewer: pinch to zoom, **Save** to the gallery (Pictures/JARVIS), **Share**, or **Edit with AI** (the edited picture appears in the chat). `/gallery` or **+ > My pictures and files** shows all of them. |
> | **Draw and edit** | Say "draw a logo ...", "make this photo black and white" (with a photo attached) or "change the last picture to ..."; or type `/image <description>`. Works with **Gemini** (gemini-2.5-flash-image), **ChatGPT** (gpt-image-1) and **OpenRouter** (image-capable model, e.g. google/gemini-2.5-flash-image). Claude cannot make pictures; the chat says so. The image model can be changed per provider in Settings > AI Providers. |
> | **Files and zips** | "Make me a CSV of ...", "write a Python project and zip it", "make a Word document / PDF about ...". The chat creates real **txt, csv, json, html, css, js, py, md, xml, docx, pdf** and **.zip** bundles. Tap a file chip: Open, Share or Save to Downloads. docx and pdf are built from plain text (no tables or pictures inside). |
>
> **Honest limits:** not compiled here (the earlier build logs were used to fix real errors, this part is new code). Picture and file creation depends on your provider and key: a free key may not allow image models. Pictures are not re-sent to the AI in later messages, only text; use "edit the last picture" to work on a picture again.
>
> **Part 17 adds** (everything from Parts 12-16 is still here):
>
> | Area | Change |
> |---|---|
> | **Voice Match** | The last welcome page and Settings > Owner voices now work like the Google Assistant voice setup: a phrase is shown ("Hey Jarvis", "Hey Jarvis, what's the weather today" ...), you say it, **its words light up while you speak**, the orb moves with your voice, a tick appears when you finish and the next phrase flies in. After five phrases your voice profile is built. Three owner slots (Owner 1, 2, 3), each can be redone or removed. At least one owner is still required on the welcome page. |
>
> **How the highlighting works (honest):** the words light up in step with the *timing and loudness* of your speech. The app does not check which words you said (that would need a speech recogniser on the same microphone, which Android phones often block). Music and non-speech are rejected before the voice profile is built.
>
> **Part 16 adds** (everything from Parts 12-15 is still here):
>
> | Area | Change |
> |---|---|
> | **Welcome setup** | Now **four pages that cannot be skipped**: name, persona, API key (it is **checked** before you continue; "Use it anyway" appears only if the check fails), and **owner voices**. Back works only between pages. |
> | **Owner voices (up to 3)** | Same animated page. Each owner records 3 short phrases (speech is checked, music is rejected). Jarvis answers **only** voices that match one of the owners. Manage them in Settings > Owner voices. |
> | **Math tab removed** | The Home tile is gone (it is now **Schedule**). Maths works in Chat with text, photos and PDFs. |
> | **Call Assistant** | New default option **Nothing**: Jarvis answers, asks your question and forwards the caller's message to you (notification, PC, and an optional text to a number you choose). The opening question audio is prepared **while the phone rings**, so it starts the moment the call is picked up, in your persona's voice, pitch and speed. Everything runs in the background service. |
> | **Schedule** | Settings > Schedule, the Home tile, `/schedule 18:30 call Rahim [daily]`, or by voice: schedule **any task**. When the time comes JARVIS opens by itself and does it with its tools (call, WhatsApp, music, apps, web). |
> | **Voice controls** | "stop" now cuts the spoken answer at once. "go to background" = standby until the wake word. "shut down yourself" (also Bangla/Hindi phrases) stops everything, including the call and PC services, and ends the app process. |
> | **Updates tab** | All features of Parts 12-16 are listed in the same card style. |
>
> **Honest limits:** not compiled here (the Part 15 build log was used to fix the real errors). A scheduled task needs the overlay permission so Android lets JARVIS open from the background; some phone brands still block it, then a notification appears and one tap starts the task. Owner-voice matching is a convenience lock, not a security product.

> **Part 15 adds** (all of Parts 12-14 is still here). The full 135-feature honest status table is in **FEATURES.md** (77 done, 49 partly, 7 not built, 2 impossible without a server).
>
> | Area | Change |
> |---|---|
> | **Welcome screen** | First start: three cards fly in (animated, in the app theme): **your name**, **persona**, **API key** (skip allowed). The old "no API key" speech and message are gone: if there is no key, the API card simply opens. |
> | **Real-physics games** | **Carrom Pro** (19 coins, friction, pockets, AI that plans shots by simulating them, 3 levels), **Pool** (aim guide, rack, scratch rule), **Air Hockey** (vs AI, 3 levels), restyled **Snake** and **Tic Tac Toe** (unbeatable minimax). The physics engine was unit-tested in Node (momentum and energy conservation, friction, wall bounce, pockets, no tunnelling) and the pages ran in headless Chromium without errors. They are in `plugin-store/` and `plugins/jva/`. |
> | **Call Assistant** | Now also uses Android's **call screening role** (reliable number on every Android 10+ phone). SMS mode rejects the call and texts the caller; voice mode silences the ring and answers. Request the role in the Diagnostics card. |
> | **Chat** | `/` commands (/help, /remember, /memory, /status, /remind, /note, /todo, /weather, /translate, /summarize, /pc ...). **+** menu: Deep thinking (plan, answer, check), Deep research (3 web searches, numbered sources), PDF attach (Gemini / Claude). Your memories are added to answers. |
> | **Plugins** | Install shows **what a plugin will do**; store shows **Update** when the version changes; **Build a plugin with AI**; `plugins/SDK.md`. |
> | **Security & Backup** | App lock (fingerprint / face / screen lock), privacy mode, **STOP EVERYTHING**, activity history, backup / restore file. API keys are stored encrypted (Android Keystore). |
> | **PC** | PC Tools: PC status (CPU, RAM, disk, battery), window list / focus / close, **AI analysis of the PC screen**, **command assistant** (you read the command before Run). New **web dashboard**: open `https://<pc-ip>:8765/dashboard` in a browser on the same Wi-Fi and enter the 6-digit code. |
> | **Weather** | Real forecast for any city (open-meteo.com), as a voice tool and `/weather`. |
>
> **Honest limits:** everything above was written without an Android SDK and is **not compiled or run on a phone** (the games, the physics and the PC dashboard WERE run). Cloud sync, multi-device sessions, voice cloning and emotion detection from your voice are not possible with the current design. The call assistant's voice mode can still be blocked by your phone brand: use SMS mode.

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
