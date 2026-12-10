package com.jarvis.assistant.ui.part12

import android.Manifest
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.audio.OwnerVoiceManager
import com.jarvis.assistant.audio.OwnerVoices
import com.jarvis.assistant.audio.SpeechGate
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * The "Owner voices" card, used by the welcome screens and by Settings > Owner voices.
 * Up to 3 owners; each reads 3 short phrases. Jarvis then answers ONLY these voices.
 */
class OwnerVoiceStep(
    private val activity: AppCompatActivity,
    private val askMic: () -> Unit,
    private val onChange: () -> Unit
) {
    private val phrases = listOf(
        "Say your name and today's date.",
        "Say: Hello Jarvis, only I can give you commands.",
        "Say what you plan to do today, in your own words."
    )
    private var busy = false

    private fun micOk() = ContextCompat.checkSelfPermission(activity, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** 16 kHz mono PCM16 (little endian) for [seconds], or null when the microphone is not available. */
    private suspend fun record(seconds: Int): ByteArray? = withContext(Dispatchers.IO) {
        val rate = 16000
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (min <= 0) return@withContext null
        val rec = try { AudioRecord(MediaRecorder.AudioSource.MIC, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, min * 2) } catch (e: SecurityException) { return@withContext null }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return@withContext null }
        val out = ByteArray(rate * 2 * seconds)
        var n = 0
        rec.startRecording()
        try {
            val buf = ByteArray(2048)
            while (n < out.size) {
                val r = rec.read(buf, 0, minOf(buf.size, out.size - n))
                if (r <= 0) { delay(5); continue }
                System.arraycopy(buf, 0, out, n, r); n += r
            }
        } finally { rec.stop(); rec.release() }
        out
    }

    fun build(): LinearLayout {
        val box = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        for (slot in 1..OwnerVoices.MAX) box.addView(card(slot))
        return box
    }

    private fun card(slot: Int): LinearLayout {
        val c = UiKit.card(activity)
        val has = OwnerVoices.enrolled(activity, slot)
        c.addView(UiKit.label(activity, (if (has) "\u2705 " else "\u25CB ") + "Owner $slot" + if (slot == 1) " (you)" else " (optional)", 16f, bold = true))
        val name: EditText = UiKit.input(activity, "Name", if (has) OwnerVoices.name(activity, slot) else "")
        c.addView(name)
        val status: TextView = UiKit.label(activity, if (has) "Voice saved." else "Not recorded yet.", 12f, muted = true)
        c.addView(status)
        c.addView(UiKit.button(activity, if (has) "Record again" else "Record voice (3 short phrases)") {
            if (busy) return@button
            if (!micOk()) { askMic(); status.text = "Allow the microphone, then tap again."; return@button }
            busy = true
            activity.lifecycleScope.launch {
                val vectors = ArrayList<FloatArray>()
                var i = 0
                var fails = 0
                while (i < phrases.size && fails < 6) {
                    status.text = "(" + (i + 1) + "/3) " + phrases[i] + "  Recording 5 seconds ..."
                    delay(500)
                    val pcm = record(5)
                    if (pcm == null) { status.text = "Could not use the microphone."; busy = false; return@launch }
                    val gate = SpeechGate.check(pcm)
                    val vec = if (gate.ok) OwnerVoiceManager.extractSpeakerVector(pcm) else null
                    if (vec == null) { fails++; status.text = "I did not hear clear speech (" + (if (!gate.ok) gate.reason else "too quiet") + "). Try again, a bit closer and louder."; delay(1400); continue }
                    vectors.add(vec); i++
                }
                if (vectors.size < phrases.size) { status.text = "Could not record enough clear speech. Tap to try again."; busy = false; return@launch }
                val master = OwnerVoiceManager.averageVectors(vectors)
                if (master == null) { status.text = "Could not build the voice profile."; busy = false; return@launch }
                OwnerVoices.save(activity, slot, name.text.toString().ifBlank { "Owner $slot" }, master, vectors)
                busy = false
                onChange()
            }
        })
        if (has) c.addView(UiKit.chip(activity, "Remove this owner", false) { OwnerVoices.delete(activity, slot); onChange() })
        return c
    }
}
