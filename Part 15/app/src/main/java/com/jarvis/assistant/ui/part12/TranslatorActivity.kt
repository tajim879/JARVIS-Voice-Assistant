package com.jarvis.assistant.ui.part12

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.ai.AiClient
import com.jarvis.assistant.ai.AiMessage
import com.jarvis.assistant.call.GeminiTts
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.launch
import java.util.Locale

/**
 * Live translator: two people, two languages. Tap "Speak" for a side, that person talks, Jarvis translates with the active AI
 * provider and says it aloud in the other language. "Auto" keeps listening to the two sides one after the other.
 */
class TranslatorActivity : AppCompatActivity() {

    private class Lang(val name: String, val tag: String)
    private val langs = listOf(
        Lang("English", "en-US"), Lang("Bangla", "bn-BD"), Lang("Hindi", "hi-IN"), Lang("Urdu", "ur-PK"), Lang("Arabic", "ar-SA"),
        Lang("Spanish", "es-ES"), Lang("French", "fr-FR"), Lang("German", "de-DE"), Lang("Chinese", "zh-CN"), Lang("Japanese", "ja-JP"),
        Lang("Korean", "ko-KR"), Lang("Russian", "ru-RU"), Lang("Portuguese", "pt-BR"), Lang("Turkish", "tr-TR"), Lang("Indonesian", "id-ID"),
        Lang("Malay", "ms-MY"), Lang("Thai", "th-TH"), Lang("Vietnamese", "vi-VN"), Lang("Italian", "it-IT"), Lang("Tamil", "ta-IN"),
        Lang("Nepali", "ne-NP"), Lang("Persian", "fa-IR"), Lang("Dutch", "nl-NL"), Lang("Swahili", "sw-KE")
    )
    private var a = langs[1]       // "You"
    private var b = langs[0]       // "Them"
    private var auto = false
    private var listeningSide = 0   // 0 none, 1 = A, 2 = B
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private lateinit var log: LinearLayout
    private lateinit var scroll: ScrollView
    private lateinit var status: TextView
    private lateinit var btnA: android.widget.Button
    private lateinit var btnB: android.widget.Button
    private lateinit var btnAuto: android.widget.Button

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        val col = UiKit.page(this, "Live Translator")
        col.addView(UiKit.label(this, "Pick the two languages, then tap Speak for the person who is talking.", 12f, muted = true))
        val pick = UiKit.card(this)
        val row = LinearLayout(this)
        val chipA = UiKit.chip(this, "You: " + a.name, true) {}
        val chipB = UiKit.chip(this, "Them: " + b.name, false) {}
        chipA.setOnClickListener { choose("Your language") { a = it; chipA.text = "You: " + a.name; refreshButtons() } }
        chipB.setOnClickListener { choose("Their language") { b = it; chipB.text = "Them: " + b.name; refreshButtons() } }
        row.addView(chipA); row.addView(chipB)
        pick.addView(row)
        btnA = UiKit.button(this, "") { toggleListen(1) }
        btnB = UiKit.button(this, "") { toggleListen(2) }
        btnAuto = UiKit.button(this, "") { auto = !auto; refreshButtons(); if (auto && listeningSide == 0) toggleListen(1) }
        pick.addView(btnA); pick.addView(btnB); pick.addView(btnAuto)
        status = UiKit.label(this, "", 12f, muted = true)
        pick.addView(status)
        col.addView(pick)
        log = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        col.addView(log)
        scroll = col.parent as ScrollView
        refreshButtons()
        tts = TextToSpeech(this) { }
        if (SpeechRecognizer.isRecognitionAvailable(this)) recognizer = SpeechRecognizer.createSpeechRecognizer(this)
        else status.text = "This phone has no speech recognition service. Install / enable Google speech services."
    }

    private fun refreshButtons() {
        btnA.text = (if (listeningSide == 1) "Listening (" + a.name + ") ... tap to stop" else "Speak: " + a.name + " \u2192 " + b.name)
        btnB.text = (if (listeningSide == 2) "Listening (" + b.name + ") ... tap to stop" else "Speak: " + b.name + " \u2192 " + a.name)
        btnAuto.text = if (auto) "Auto conversation: ON (tap to stop)" else "Auto conversation: OFF"
    }

    private fun choose(title: String, done: (Lang) -> Unit) {
        AlertDialog.Builder(this).setTitle(title).setItems(langs.map { it.name }.toTypedArray()) { _, i -> done(langs[i]) }.show()
    }

    private fun toggleListen(side: Int) {
        if (listeningSide != 0) { recognizer?.cancel(); listeningSide = 0; auto = false; refreshButtons(); return }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 31); return
        }
        val from = if (side == 1) a else b
        listeningSide = side; refreshButtons(); status.text = "Listening in " + from.name + " ..."
        val rec = recognizer ?: return
        rec.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onPartialResults(partialResults: Bundle?) {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
            override fun onError(error: Int) {
                val s = listeningSide; listeningSide = 0; refreshButtons()
                status.text = if (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) "Heard nothing." else "Speech error $error"
                if (auto && s != 0) toggleListen(s)          // keep waiting for the same person
            }
            override fun onResults(results: Bundle?) {
                val s = listeningSide; listeningSide = 0; refreshButtons()
                val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                if (text.isBlank()) { if (auto) toggleListen(s); return }
                translate(text, s)
            }
        })
        rec.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, from.tag).putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, from.tag))
    }

    private fun bubble(text: String, who: String, big: Boolean) {
        val v = TextView(this).apply {
            this.text = who + "\n" + text; textSize = if (big) 17f else 13f
            setTextColor(if (big) UiKit.primary(this@TranslatorActivity) else UiKit.muted(this@TranslatorActivity))
            setPadding(UiKit.dp(this@TranslatorActivity, 4), UiKit.dp(this@TranslatorActivity, 6), UiKit.dp(this@TranslatorActivity, 4), UiKit.dp(this@TranslatorActivity, 2))
        }
        log.addView(v)
        scroll.post { scroll.fullScroll(ScrollView.FOCUS_DOWN) }
    }

    private fun translate(text: String, side: Int) {
        val from = if (side == 1) a else b
        val to = if (side == 1) b else a
        bubble(text, from.name, false)
        status.text = "Translating ..."
        lifecycleScope.launch {
            val r = AiClient.chat(this@TranslatorActivity,
                "You are a live interpreter. Translate the user's sentence from ${from.name} to ${to.name}. Keep names, numbers and tone. Output ONLY the translation, nothing else.",
                listOf(AiMessage("user", text)), strong = false)
            if (!r.ok) { status.text = "Translation failed: " + r.error; return@launch }
            val out = r.text!!.trim()
            bubble(out, to.name, true)
            status.text = "Speaking ..."
            speak(out, to)
            status.text = ""
            if (auto) toggleListen(if (side == 1) 2 else 1)       // now the other person answers
        }
    }

    private suspend fun speak(text: String, lang: Lang) {
        val t = tts
        val loc = Locale.forLanguageTag(lang.tag)
        if (t != null && t.isLanguageAvailable(loc) >= TextToSpeech.LANG_AVAILABLE) {
            t.language = loc
            t.speak(text, TextToSpeech.QUEUE_FLUSH, null, "tr")
            kotlinx.coroutines.delay(400L + text.length * 70L)       // simple wait so the microphone does not hear the voice
        } else {
            val prefs = com.jarvis.assistant.JarvisApp.instance.preferences
            val persona = CustomPersonas.find(this, prefs.personality)
            GeminiTts.speak(this, text, persona?.voice ?: prefs.voice, "", 0f, 1f, lang.name)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 31 && grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) toggleListen(1)
        else if (requestCode == 31) Toast.makeText(this, "Microphone permission is needed", Toast.LENGTH_SHORT).show()
    }

    override fun onDestroy() {
        recognizer?.destroy(); tts?.shutdown()
        super.onDestroy()
    }
}
