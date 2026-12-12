package com.jarvis.assistant.ui.part12

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Listens for ONE phrase, "Voice Match" style. While you speak it reports how far through the phrase you are (so the words can light up
 * in step with your voice) and the loudness (so the orb can move). It ends by itself when you stop talking.
 * Highlighting follows the TIMING of your speech; it does not check which words you said.
 */
class VoiceMatchRecorder {

    class Result(val pcm: ByteArray?, val error: String?)

    private val main = Handler(Looper.getMainLooper())

    /** [expectedSeconds]: how long the phrase normally takes. Callbacks run on the main thread. progress is 0..1, level is 0..1. */
    suspend fun listen(expectedSeconds: Double, onLevel: (Float) -> Unit, onProgress: (Float) -> Unit): Result = withContext(Dispatchers.IO) {
        val rate = 16000
        val minBuf = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (minBuf <= 0) return@withContext Result(null, "The microphone is not available.")
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.MIC, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, minBuf * 4)
        } catch (e: SecurityException) { return@withContext Result(null, "Allow the microphone first.") }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return@withContext Result(null, "The microphone is busy. Close other voice apps and try again.") }

        val frameBytes = rate / 20 * 2                       // 50 ms
        val buf = ByteArray(frameBytes)
        val out = ByteArrayOutputStream()
        var noise = 0.0
        var frames = 0
        var voicedSec = 0.0
        var started = false
        var startedAt = 0L
        var silenceMs = 0
        var peak = 0.0
        val begin = System.currentTimeMillis()
        rec.startRecording()
        try {
            while (true) {
                var got = 0
                while (got < frameBytes) {
                    val n = rec.read(buf, got, frameBytes - got)
                    if (n <= 0) { delay(5); if (System.currentTimeMillis() - begin > 30_000) break else continue }
                    got += n
                }
                if (got < frameBytes) return@withContext Result(null, "The microphone stopped.")
                out.write(buf, 0, frameBytes)
                var e = 0.0
                var i = 0
                while (i + 1 < frameBytes) { val v = ((buf[i + 1].toInt() shl 8) or (buf[i].toInt() and 0xFF)).toShort().toDouble(); e += v * v; i += 2 }
                val rms = sqrt(e / (frameBytes / 2))
                peak = max(peak, rms)
                frames++
                if (frames <= 6) { noise = max(noise, rms); continue }     // first 300 ms: measure the room noise
                val voiced = rms > max(500.0, noise * 2.5)
                if (voiced) { voicedSec += 0.05; silenceMs = 0; if (!started) { started = true; startedAt = System.currentTimeMillis() } }
                else if (started) silenceMs += 50
                val progress = if (started) min(0.92, voicedSec / expectedSeconds).toFloat() else 0f
                val level = min(1f, (rms / 7000.0).toFloat())
                if (frames % 3 == 0) main.post { onLevel(if (voiced) level else level * 0.3f); onProgress(progress) }      // about 7 UI updates per second: light on weak phones
                val now = System.currentTimeMillis()
                if (!started && now - begin > 9000) return@withContext Result(null, "I did not hear you. Tap the microphone and try again.")
                if (started) {
                    val enough = voicedSec >= expectedSeconds * 0.6
                    if ((enough && silenceMs >= 800) || silenceMs >= 1600 || now - startedAt > 12_000) break
                }
            }
        } finally { try { rec.stop() } catch (e: Exception) { }; rec.release() }
        if (voicedSec < 0.5) return@withContext Result(null, "That was too short. Say the whole phrase.")
        if (peak < 900) return@withContext Result(null, "That was too quiet. Speak a little louder.")
        Result(out.toByteArray(), null)
    }
}
