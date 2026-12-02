package com.jarvis.assistant.ui.part12

import android.Manifest
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Bundle
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.data.CustomPersona
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Create / edit one custom persona (you can keep two).
 *  - "Analyze a real voice": record ~10 s of someone speaking; pitch, pace, loudness and expressiveness are
 *    measured on the phone and turned into a gender, the closest Gemini voice, a tone and a style note.
 *  - or pick everything by hand (tone: sweet, romantic, angry, careful, calm, playful).
 */
class CustomPersonaActivity : AppCompatActivity() {

    companion object { const val EXTRA_ID = "persona_id" }

    private var editingId: String? = null
    private var gender = "female"
    private var tone = "sweet"
    private var voice = "Leda"
    private var source = "manual"
    private var notes = ""
    private var pitchHz = 0
    private var pace = "normal"
    private lateinit var nameInput: EditText
    private lateinit var status: TextView
    private lateinit var toneRow: LinearLayout
    private lateinit var voiceRow: LinearLayout
    private lateinit var genderRow: LinearLayout

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        editingId = intent.getStringExtra(EXTRA_ID)
        CustomPersonas.all(this).firstOrNull { it.id == editingId }?.let {
            gender = it.gender; tone = it.tone; voice = it.voice; source = it.source; notes = it.styleNotes
            pitchHz = it.pitchHz; pace = it.pace
        }
        val col = UiKit.page(this, "Custom persona")
        val card = UiKit.card(this)
        card.addView(UiKit.label(this, "Name", 13f, muted = true))
        nameInput = UiKit.input(this, "e.g. Mira", CustomPersonas.all(this).firstOrNull { it.id == editingId }?.name ?: "")
        card.addView(nameInput)
        col.addView(card)

        val voiceCard = UiKit.card(this)
        voiceCard.addView(UiKit.label(this, "Copy the style of a real voice", 15f, bold = true))
        voiceCard.addView(UiKit.label(this,
            "Record about 10 seconds of the person talking. The app measures pitch, speed, volume and expressiveness on your phone " +
                "(nothing is uploaded), picks the closest built-in voice and then tunes the pitch and speed of Jarvis's speech to match it. " +
                "The tone of the voice (timbre) cannot be copied exactly.", 12f, muted = true))
        status = UiKit.label(this, if (notes.isNotBlank()) notes else "No recording yet", 12f, muted = true)
        voiceCard.addView(UiKit.button(this, "Record and analyze a voice") { startAnalysis() })
        voiceCard.addView(status)
        col.addView(voiceCard)

        val manual = UiKit.card(this)
        manual.addView(UiKit.label(this, "Manual settings", 15f, bold = true))
        manual.addView(UiKit.label(this, "Gender", 13f, muted = true))
        genderRow = LinearLayout(this); manual.addView(genderRow)
        manual.addView(UiKit.label(this, "How should she/he speak?", 13f, muted = true))
        toneRow = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        manual.addView(toneRow)
        manual.addView(UiKit.label(this, "Voice", 13f, muted = true))
        voiceRow = LinearLayout(this); manual.addView(voiceRow)
        col.addView(manual)
        refreshChips()

        col.addView(UiKit.button(this, "Save persona") { save() })
        if (editingId != null) {
            col.addView(UiKit.button(this, "Delete this persona") {
                CustomPersonas.delete(this, editingId!!)
                finish()
            })
        }
    }

    private fun refreshChips() {
        genderRow.removeAllViews()
        for (g in listOf("female", "male")) {
            genderRow.addView(UiKit.chip(this, g, g == gender) {
                gender = g
                voice = if (g == "female") CustomPersonas.FEMALE_VOICES.first() else CustomPersonas.MALE_VOICES.first()
                refreshChips()
            })
        }
        toneRow.removeAllViews()
        val row1 = LinearLayout(this); val row2 = LinearLayout(this)
        CustomPersonas.TONES.forEachIndexed { i, t ->
            (if (i < 3) row1 else row2).addView(UiKit.chip(this, t, t == tone) { tone = t; refreshChips() })
        }
        toneRow.addView(row1); toneRow.addView(row2)
        voiceRow.removeAllViews()
        val list = if (gender == "female") CustomPersonas.FEMALE_VOICES else CustomPersonas.MALE_VOICES
        for (v in list) voiceRow.addView(UiKit.chip(this, v, v == voice) { voice = v; refreshChips() })
    }

    private fun startAnalysis() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 77)
            return
        }
        status.text = "Recording ... speak naturally for 10 seconds"
        lifecycleScope.launch {
            val pcm = withContext(Dispatchers.IO) { record(10) }
            if (pcm == null) { status.text = "Could not record. Check the microphone permission."; return@launch }
            status.text = "Analyzing ..."
            val result = withContext(Dispatchers.Default) { CustomPersonas.analyze(pcm) }
            if (result == null) {
                status.text = "I could not hear a clear voice. Try again closer to the microphone."
                return@launch
            }
            gender = result.gender; voice = result.voice; tone = result.tone
            source = "voice"; notes = result.summary
            pitchHz = result.pitchHz.toInt(); pace = result.pace
            status.text = "Result: " + result.summary + ". Change the tone below if you want."
            refreshChips()
        }
    }

    private suspend fun record(seconds: Int): ShortArray? {
        val rate = 16000
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (min <= 0) return null
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.MIC, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, min * 2)
        } catch (e: SecurityException) { return null }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return null }
        val out = ShortArray(rate * seconds)
        var n = 0
        rec.startRecording()
        try {
            val buf = ShortArray(1024)
            while (n < out.size) {
                val r = rec.read(buf, 0, minOf(buf.size, out.size - n))
                if (r <= 0) { delay(5); continue }
                System.arraycopy(buf, 0, out, n, r)
                n += r
            }
        } finally {
            rec.stop(); rec.release()
        }
        return out
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 77 && grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) startAnalysis()
    }

    private fun save() {
        val name = nameInput.text.toString().trim()
        if (name.isEmpty()) { Toast.makeText(this, "Give the persona a name", Toast.LENGTH_SHORT).show(); return }
        val p = CustomPersona(editingId ?: CustomPersonas.newId(), name, gender, tone, voice, source, notes, pitchHz, pace)
        if (!CustomPersonas.save(this, p)) {
            Toast.makeText(this, "You can only keep 2 custom personas. Delete one first.", Toast.LENGTH_LONG).show()
            return
        }
        Toast.makeText(this, "Saved. Choose it in Persona & Voice.", Toast.LENGTH_SHORT).show()
        finish()
    }
}
