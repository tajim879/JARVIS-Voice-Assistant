package com.jarvis.assistant.call

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.media.PlaybackParams
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Base64
import com.jarvis.assistant.ai.AiProvider
import com.jarvis.assistant.ai.AiSettings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Speaks a sentence with the persona's Gemini voice (any language). Falls back to Android's own text-to-speech. */
object GeminiTts {
    private const val RATE = 24000
    private const val MODEL = "gemini-2.5-flash-preview-tts"
    private val http = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).build()

    /** Returns raw 24 kHz 16-bit mono PCM or null. */
    private fun synthesize(context: Context, text: String, voice: String, style: String): ByteArray? {
        val key = AiSettings.key(context, AiProvider.GEMINI)
        if (key.isEmpty()) return null
        val prompt = if (style.isBlank()) text else "Say this in a $style voice: $text"
        val body = JSONObject()
            .put("contents", JSONArray().put(JSONObject().put("parts", JSONArray().put(JSONObject().put("text", prompt)))))
            .put("generationConfig", JSONObject()
                .put("responseModalities", JSONArray().put("AUDIO"))
                .put("speechConfig", JSONObject().put("voiceConfig", JSONObject().put("prebuiltVoiceConfig", JSONObject().put("voiceName", voice)))))
        val req = Request.Builder()
            .url("https://generativelanguage.googleapis.com/v1beta/models/$MODEL:generateContent")
            .header("x-goog-api-key", key)
            .post(body.toString().toRequestBody("application/json".toMediaType())).build()
        return try {
            http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) return null
                val data = JSONObject(r.body?.string().orEmpty()).optJSONArray("candidates")?.optJSONObject(0)
                    ?.optJSONObject("content")?.optJSONArray("parts")?.optJSONObject(0)?.optJSONObject("inlineData")?.optString("data")
                if (data.isNullOrBlank()) null else Base64.decode(data, Base64.DEFAULT)
            }
        } catch (e: Exception) { null }
    }

    private fun pitchOf(pcm: ByteArray): Float {
        val n = pcm.size / 2
        val ests = ArrayList<Float>()
        var start = 0
        while (start + 1000 <= n && ests.size < 40) {
            val s = ShortArray(1000) { i -> ((pcm[2 * (start + i) + 1].toInt() shl 8) or (pcm[2 * (start + i)].toInt() and 0xFF)).toShort() }
            var zero = 0.0; for (v in s) zero += v.toDouble() * v
            if (zero / 1000 > 250000.0) {
                var best = 0.0; var lag0 = 0
                for (lag in RATE / 400..RATE / 70) {
                    var a = 0.0; var k = 0
                    while (k + lag < 1000) { a += s[k].toDouble() * s[k + lag]; k++ }
                    if (a > best) { best = a; lag0 = lag }
                }
                if (lag0 > 0 && best / zero > 0.55) ests.add(RATE.toFloat() / lag0)
            }
            start += 3000
        }
        return if (ests.size < 3) 0f else ests.sorted()[ests.size / 2]
    }

    /** Plays PCM and blocks until it has finished. Pitch / speed follow the custom persona when it was made from a voice. */
    private fun play(pcm: ByteArray, targetPitch: Float, speed: Float) {
        val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        val fmt = AudioFormat.Builder().setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build()
        val track = AudioTrack.Builder().setAudioAttributes(attrs).setAudioFormat(fmt)
            .setBufferSizeInBytes(pcm.size.coerceAtLeast(AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)))
            .setTransferMode(AudioTrack.MODE_STATIC).build()
        try {
            track.write(pcm, 0, pcm.size)
            var ratio = 1f
            if (targetPitch > 0f) { val own = pitchOf(pcm); if (own > 0f) ratio = (targetPitch / own).coerceIn(0.7f, 1.45f) }
            try { track.playbackParams = PlaybackParams().setPitch(ratio).setSpeed(speed) } catch (e: Exception) { }
            track.play()
            val ms = (pcm.size / 2.0 / RATE * 1000 / speed).toLong() + 250
            Thread.sleep(ms)
        } finally { try { track.stop() } catch (e: Exception) { }; track.release() }
    }

    private fun cacheFile(context: Context, text: String, voice: String, style: String): java.io.File {
        val h = java.security.MessageDigest.getInstance("SHA-1").digest("$voice|$style|$text".toByteArray()).joinToString("") { "%02x".format(it) }.take(24)
        return java.io.File(context.cacheDir, "callgreet_$h.pcm")
    }

    /** Part 16: the audio of the opening question is made BEFORE the call is picked up (cached on disk), so it starts the moment Jarvis answers. */
    suspend fun prepare(context: Context, text: String, voice: String, style: String): ByteArray? = withContext(Dispatchers.IO) {
        val f = cacheFile(context, text, voice, style)
        if (f.exists() && f.length() > 2000) return@withContext f.readBytes()
        val pcm = synthesize(context, text, voice, style)
        if (pcm != null && pcm.size > 2000) { try { f.writeBytes(pcm) } catch (e: Exception) { } ; pcm } else null
    }

    /** Plays audio made by [prepare]; falls back to the phone's own voice when there is none. */
    suspend fun speakPrepared(context: Context, pcm: ByteArray?, text: String, targetPitch: Float, speed: Float, langName: String?) =
        withContext(Dispatchers.IO) { if (pcm != null) play(pcm, targetPitch, speed) else androidSpeak(context, text, langName) }

    /** Speaks [text]. [langName] (e.g. "Bengali") is only used by the Android fallback voice. */
    suspend fun speak(context: Context, text: String, voice: String, style: String, targetPitch: Float, speed: Float, langName: String?) =
        withContext(Dispatchers.IO) {
            val pcm = synthesize(context, text, voice, style)
            if (pcm != null && pcm.size > 2000) play(pcm, targetPitch, speed) else androidSpeak(context, text, langName)
        }

    private fun androidSpeak(context: Context, text: String, langName: String?) {
        val latch = CountDownLatch(1)
        var tts: TextToSpeech? = null
        tts = TextToSpeech(context.applicationContext) { status ->
            val t = tts
            if (status != TextToSpeech.SUCCESS || t == null) { latch.countDown(); return@TextToSpeech }
            val loc = Locale.getAvailableLocales().firstOrNull { langName != null && it.getDisplayLanguage(Locale.ENGLISH).equals(langName, true) } ?: Locale.getDefault()
            t.language = loc
            t.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(id: String?) {}
                override fun onDone(id: String?) { latch.countDown() }
                @Deprecated("Deprecated in Java") override fun onError(id: String?) { latch.countDown() }
            })
            t.speak(text, TextToSpeech.QUEUE_FLUSH, null, "call")
        }
        latch.await(30, TimeUnit.SECONDS)
        try { tts?.shutdown() } catch (e: Exception) { }
    }
}
