package com.jarvis.assistant.ai

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.Settings
import androidx.core.content.ContextCompat
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.pro.PhoneLink

/**
 * "Jarvis can read the Jarvis system": a plain-language map of the app plus its live setup state, given to the
 * chat and the live voice model so Jarvis can tell the user exactly what is missing and where to tap.
 */
object SystemKnowledge {

    fun build(context: Context): String {
        val app = context.applicationContext
        val prefs = try { JarvisApp.instance.preferences } catch (e: Exception) { null }
        fun granted(p: String) = ContextCompat.checkSelfPermission(app, p) == PackageManager.PERMISSION_GRANTED
        val provider = AiSettings.active(app)
        val state = StringBuilder()
        state.append("- Chat/Math/Research AI provider: ").append(provider.label)
            .append(if (AiSettings.isReady(app)) " (key saved)" else " (NO KEY YET)").append('\n')
        state.append("- Gemini key for live voice: ").append(if (AiSettings.key(app, AiProvider.GEMINI).isNotEmpty()) "saved" else "missing").append('\n')
        state.append("- Microphone permission: ").append(if (granted(Manifest.permission.RECORD_AUDIO)) "granted" else "NOT granted").append('\n')
        state.append("- Camera permission: ").append(if (granted(Manifest.permission.CAMERA)) "granted" else "NOT granted").append('\n')
        state.append("- Overlay (draw over apps): ").append(if (Settings.canDrawOverlays(app)) "allowed" else "not allowed").append('\n')
        state.append("- Owner voice lock: ").append(if (prefs?.hasOwnerVoiceProfile() == true) "enrolled" else "not enrolled").append('\n')
        state.append("- Active persona: ").append(prefs?.personality ?: "Jarvis Pro").append(" (custom personas saved: ")
            .append(CustomPersonas.all(app).size).append("/2)\n")
        state.append("- PC Control: ").append(if (PhoneLink.isConfigured(app)) "paired with " + PhoneLink.pcName(app).ifEmpty { "a PC" } else "not paired").append('\n')
        return """
[JARVIS SYSTEM MAP - you can read this app's own setup and help the user configure it]
Where things are (bottom tabs: Home, Chat, Updates, Settings):
- Settings > AI Providers: choose ChatGPT, Gemini, Claude, OpenRouter or a custom OpenAI-compatible server, paste the API key, type the model, tap Test.
- Settings > Gemini Live API & Model: key and model for the live voice conversation.
- Settings > Persona & Voice: Jarvis Pro, Girlfriend, Boyfriend and up to 2 custom personas (record a real voice or pick the tone by hand).
- Settings > Owner Voice: enroll your voice so Jarvis answers only you (stricter threshold = safer).
- Settings > PC Control: run the JARVIS PC Agent on the PC, type its 6-digit code here; works both ways and starts by itself.
- Settings > Plugins: import .jva plugin files (games, coding, tools); they plug in automatically.
- Settings > Call Assistant: Jarvis answers calls for you (question, favorite numbers, "Now I am" options, SMS-only mode, Diagnostics card).
- Settings > Routines: silent times (school, office, sleep) and reminders (meals, water). Settings > Live Translator. Settings > PC Tools. Settings > Security & Backup (app lock, privacy mode, emergency stop, history, backup).
- Settings > Plugins: Plugin Store (one tap), Build a plugin with AI, import files. Chat: type /help for commands; the + button adds photos, PDFs, files, Deep thinking and Deep research.
- Home: Screen share, Memories, Language, Currency (live crypto + fiat), Math (type or add a picture with +), Jarvis Eyes (front or back camera, automatic).
Current setup state:
$state
When the user asks how to set something up, read this state, say what is missing and give the exact tap path. Never invent settings that are not in this map.
${com.jarvis.assistant.pro.JvaPlugins.promptBlock(app)}
""".trimIndent()
    }

    /** Short version for the live voice prompt. */
    fun forPrompt(): String = try { build(JarvisApp.instance) } catch (e: Exception) { "" }
}
