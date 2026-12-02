package com.jarvis.assistant.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.sqrt

/** A persona the user made (max 2): from a real voice analysis or by hand. */
data class CustomPersona(
    val id: String,
    val name: String,
    val gender: String,        // "female" | "male"
    val tone: String,          // sweet | romantic | angry | careful | calm | playful
    val voice: String,         // Gemini prebuilt voice name
    val source: String,        // "voice" | "manual"
    val styleNotes: String,    // plain-language description from the voice analysis (or empty)
    val pitchHz: Int = 0,      // Part 13: measured pitch of the recorded voice (0 = not measured). Playback is tuned to it.
    val pace: String = "normal" // slow | normal | fast
) {
    val key: String get() = CustomPersonas.PREFIX + id
}

object CustomPersonas {
    const val PREFIX = "custom:"
    const val MAX = 2
    private const val PREFS = "jarvis_custom_personas"

    val TONES = listOf("sweet", "romantic", "angry", "careful", "calm", "playful")
    val FEMALE_VOICES = listOf("Leda", "Aoede", "Kore")
    val MALE_VOICES = listOf("Puck", "Charon", "Fenrir", "Orus")

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun all(ctx: Context): List<CustomPersona> {
        val raw = prefs(ctx).getString("list", "[]") ?: "[]"
        val out = ArrayList<CustomPersona>()
        try {
            val arr = JSONArray(raw)
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                out.add(
                    CustomPersona(
                        o.getString("id"), o.getString("name"), o.optString("gender", "female"),
                        o.optString("tone", "sweet"), o.optString("voice", "Leda"),
                        o.optString("source", "manual"), o.optString("notes", ""),
                        o.optInt("pitch", 0), o.optString("pace", "normal")
                    )
                )
            }
        } catch (e: Exception) { /* ignore broken data */ }
        return out
    }

    fun find(ctx: Context, key: String?): CustomPersona? =
        if (key != null && key.startsWith(PREFIX)) all(ctx).firstOrNull { it.key == key } else null

    /** Returns false when two personas already exist (and this is a new one). */
    fun save(ctx: Context, p: CustomPersona): Boolean {
        val list = all(ctx).toMutableList()
        val idx = list.indexOfFirst { it.id == p.id }
        if (idx >= 0) list[idx] = p else {
            if (list.size >= MAX) return false
            list.add(p)
        }
        write(ctx, list)
        return true
    }

    fun delete(ctx: Context, id: String) = write(ctx, all(ctx).filter { it.id != id })

    private fun write(ctx: Context, list: List<CustomPersona>) {
        val arr = JSONArray()
        for (p in list) {
            arr.put(
                JSONObject().put("id", p.id).put("name", p.name).put("gender", p.gender).put("tone", p.tone)
                    .put("voice", p.voice).put("source", p.source).put("notes", p.styleNotes)
                    .put("pitch", p.pitchHz).put("pace", p.pace)
            )
        }
        prefs(ctx).edit().putString("list", arr.toString()).apply()
    }

    fun newId(): String = java.lang.Long.toString(System.currentTimeMillis(), 36)

    /** The text that goes into the Gemini Live / chat system prompt, or null when the key is not a custom persona. */
    fun promptFor(personality: String): String? {
        if (!personality.startsWith(PREFIX)) return null
        val ctx = try { com.jarvis.assistant.JarvisApp.instance } catch (e: Exception) { return null }
        val p = find(ctx, personality) ?: return null
        return buildPrompt(p)
    }

    fun buildPrompt(p: CustomPersona): String {
        val toneText = when (p.tone) {
            "angry" -> "Speak with a firm, intense, short-tempered edge: blunt, fiery, impatient with excuses, but never abusive, never hateful, and still genuinely helpful and accurate."
            "romantic" -> "Speak in a warm, romantic, tender and affectionate way: soft, caring, a little poetic, attentive to feelings."
            "sweet" -> "Speak sweetly and gently, with kindness, small compliments and a smiling voice."
            "careful" -> "Speak carefully and precisely: calm, thoughtful, double-checking facts, warning about risks, never rushing."
            "playful" -> "Speak playfully: light jokes, teasing, high energy, but still useful."
            else -> "Speak calmly, steadily and kindly."
        }
        val gender = if (p.gender == "male") "You are male; use masculine forms of speech where the language has them."
        else "You are female; use feminine forms of speech where the language has them."
        val notes = if (p.styleNotes.isNotBlank()) "\n- Voice style to imitate in wording and rhythm: ${p.styleNotes}" else ""
        return """
[PERSONALITY: Custom persona "${p.name}"]
- Your name is ${p.name}. $gender
- $toneText$notes
- Speaking pace: ${p.pace}.
- Always stay accurate and truly helpful whatever the tone. Call the user by the name in the user context.
""".trimIndent()
    }

    // ------------------------------------------------------------------ voice analysis (on the device, nothing is uploaded)

    class Analysis(
        val pitchHz: Double, val pitchVariation: Double, val pace: String, val loudness: String,
        val gender: String, val voice: String, val tone: String, val summary: String
    )

    /**
     * Measures a short 16 kHz mono PCM recording: pitch (autocorrelation), pitch movement, speaking pace and loudness.
     * It cannot copy a voice: it picks the closest Gemini voice and writes a style description for the persona.
     */
    fun analyze(pcm: ShortArray, sampleRate: Int = 16000): Analysis? {
        val frame = sampleRate / 25            // 40 ms
        if (pcm.size < frame * 20) return null
        val pitches = ArrayList<Double>()
        val energies = ArrayList<Double>()
        var i = 0
        while (i + frame <= pcm.size) {
            var e = 0.0
            for (k in 0 until frame) { val v = pcm[i + k].toDouble(); e += v * v }
            val rms = sqrt(e / frame)
            energies.add(rms)
            i += frame
        }
        val sorted = energies.sorted()
        val gate = maxOf(300.0, sorted[(sorted.size * 0.6).toInt().coerceAtMost(sorted.size - 1)] * 0.8)
        var voiced = 0
        i = 0
        var idx = 0
        val minLag = sampleRate / 400
        val maxLag = sampleRate / 70
        while (i + frame <= pcm.size) {
            if (energies[idx] > gate) {
                voiced++
                var best = 0.0; var bestLag = 0
                var zero = 0.0
                for (k in 0 until frame) zero += pcm[i + k].toDouble() * pcm[i + k]
                for (lag in minLag..maxLag) {
                    var s = 0.0
                    var k = 0
                    while (k + lag < frame) { s += pcm[i + k].toDouble() * pcm[i + k + lag]; k++ }
                    if (s > best) { best = s; bestLag = lag }
                }
                if (bestLag > 0 && zero > 0 && best / zero > 0.35) pitches.add(sampleRate.toDouble() / bestLag)
            }
            i += frame; idx++
        }
        if (pitches.size < 8) return null
        val ps = pitches.sorted()
        val median = ps[ps.size / 2]
        val spread = (ps[(ps.size * 0.9).toInt().coerceAtMost(ps.size - 1)] - ps[(ps.size * 0.1).toInt()]) / median
        // syllable-like energy peaks per second of speech
        var peaks = 0
        for (n in 1 until energies.size - 1) {
            if (energies[n] > gate && energies[n] > energies[n - 1] && energies[n] >= energies[n + 1]) peaks++
        }
        val seconds = pcm.size.toDouble() / sampleRate
        val rate = peaks / seconds
        val pace = when { rate < 2.2 -> "slow"; rate < 4.0 -> "normal"; else -> "fast" }
        val avgRms = energies.filter { it > gate }.average()
        val loud = when { avgRms < 1200 -> "soft"; avgRms < 3500 -> "normal"; else -> "loud" }
        val gender = if (median >= 165) "female" else "male"
        val voice = if (gender == "female") {
            when { median >= 230 -> "Aoede"; median >= 190 -> "Leda"; else -> "Kore" }
        } else {
            when { pace == "fast" && loud != "soft" -> "Fenrir"; median >= 125 -> "Puck"; median >= 100 -> "Orus"; else -> "Charon" }
        }
        val tone = when {
            loud == "loud" && pace == "fast" -> "angry"
            loud == "soft" && pace == "slow" -> "careful"
            loud == "soft" -> "romantic"
            spread > 0.55 -> "playful"
            else -> "sweet"
        }
        val summary = "$gender voice, pitch about ${median.toInt()} Hz, " +
            (if (spread > 0.55) "very expressive" else "even") + " intonation, $pace pace, $loud volume"
        return Analysis(median, spread, pace, loud, gender, voice, tone, summary)
    }

}
