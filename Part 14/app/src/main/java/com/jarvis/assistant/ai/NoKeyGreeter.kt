package com.jarvis.assistant.ai

import android.content.Context
import android.speech.tts.TextToSpeech
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.data.model.GeminiConstants
import java.util.Locale

/**
 * Part 14: when JARVIS is started without an API key, the persona that is selected speaks (with the phone's own voice,
 * pitch and speed set to the persona) and tells the user to add a key first. No internet or key is needed for this.
 */
object NoKeyGreeter {
    private var greetedThisProcess = false
    private var tts: TextToSpeech? = null

    fun hasAnyKey(context: Context): Boolean =
        AiProvider.values().any { it != AiProvider.CUSTOM && AiSettings.key(context, it).isNotEmpty() } ||
            (AiSettings.active(context) == AiProvider.CUSTOM && AiSettings.isReady(context))

    /** Once per app start, only when there is no key at all. */
    fun greetOnceIfNoKey(context: Context) {
        if (greetedThisProcess || hasAnyKey(context)) return
        greetedThisProcess = true
        speak(context)
    }

    fun speak(context: Context) {
        val app = context.applicationContext
        val prefs = JarvisApp.instance.preferences
        val persona = CustomPersonas.find(app, prefs.personality)
        val name = persona?.name ?: when (prefs.personality) {
            GeminiConstants.PERSONALITY_GIRLFRIEND -> "Pari"
            GeminiConstants.PERSONALITY_BOYFRIEND -> "Kabir"
            else -> "Jarvis"
        }
        val tone = persona?.tone ?: when (prefs.personality) {
            GeminiConstants.PERSONALITY_GIRLFRIEND, GeminiConstants.PERSONALITY_BOYFRIEND -> "romantic"
            GeminiConstants.PERSONALITY_PROFESSIONAL, GeminiConstants.PERSONALITY_FOCUS -> "careful"
            else -> "calm"
        }
        val female = persona?.gender == "female" || prefs.personality == GeminiConstants.PERSONALITY_GIRLFRIEND
        val user = prefs.userName
        val lang = prefs.language.lowercase(Locale.ROOT)
        val bn = lang.contains("bang") || lang.contains("bengal") || lang == "bn"
        val text = if (bn) bangla(tone, user, name) else english(tone, user, name)
        val pitch = if (persona != null && persona.pitchHz in 60..450) (persona.pitchHz / (if (female) 210f else 120f)).coerceIn(0.6f, 1.6f) else if (female) 1.15f else 0.9f
        val rate = when (persona?.pace) { "slow" -> 0.85f; "fast" -> 1.15f; else -> 1f }

        tts?.shutdown()
        var engine: TextToSpeech? = null
        engine = TextToSpeech(app) { status ->
            val t = engine ?: return@TextToSpeech
            if (status != TextToSpeech.SUCCESS) return@TextToSpeech
            val want = if (bn) Locale("bn", "BD") else Locale.getDefault().takeIf { t.isLanguageAvailable(it) >= TextToSpeech.LANG_AVAILABLE } ?: Locale.US
            if (t.isLanguageAvailable(want) >= TextToSpeech.LANG_AVAILABLE) t.language = want
            else { t.language = Locale.US }
            val usedBangla = bn && t.isLanguageAvailable(Locale("bn", "BD")) >= TextToSpeech.LANG_AVAILABLE
            t.setPitch(pitch); t.setSpeechRate(rate)
            t.speak(if (bn && !usedBangla) english(tone, user, name) else text, TextToSpeech.QUEUE_FLUSH, null, "nokey")
        }
        tts = engine
    }

    private fun english(tone: String, user: String, n: String) = when (tone) {
        "angry" -> "$user! I am $n. How do you expect me to talk without an API key? Open Settings, then AI Providers, add your key, and then we will talk."
        "romantic" -> "Hi $user, it's $n. I would love to talk to you, but I do not have an API key yet. Please open Settings, then AI Providers, and add it for me."
        "sweet" -> "Hello $user, I am $n. I am so happy you are here! Please add an API key in Settings, AI Providers, so I can talk to you."
        "careful" -> "Hello $user, I am $n. Before we begin, please add an API key in Settings, then AI Providers. After that everything will work."
        "playful" -> "Heyyy $user! $n here, but my voice box has no API key. Settings, AI Providers, drop the key in, and let's go!"
        else -> "Hello $user, I am $n. I can not start yet because there is no API key. Please open Settings, then AI Providers, and add one."
    }

    private fun bangla(tone: String, user: String, n: String) = when (tone) {
        "angry" -> "$user! আমি $n। API key ছাড়া আমি কীভাবে কথা বলব? Settings এ গিয়ে AI Providers এ key দাও, তারপর কথা হবে।"
        "romantic" -> "$user, আমি $n। তোমার সাথে কথা বলতে খুব ইচ্ছে করছে, কিন্তু আমার API key নেই। Settings এ AI Providers এ key টা দিয়ে দাও।"
        "sweet" -> "হ্যালো $user, আমি $n। তুমি এসেছ, কী ভালো! Settings এ AI Providers এ API key দাও, তাহলে কথা বলতে পারব।"
        "careful" -> "হ্যালো $user, আমি $n। শুরু করার আগে Settings এ AI Providers এ একটি API key যোগ করো। তারপর সব ঠিকঠাক চলবে।"
        "playful" -> "এই $user! আমি $n, কিন্তু আমার গলায় API key নেই! Settings এ AI Providers এ key দাও, তারপর শুরু!"
        else -> "হ্যালো $user, আমি $n। API key না থাকায় শুরু করতে পারছি না। Settings এ AI Providers এ একটি key দাও।"
    }
}
