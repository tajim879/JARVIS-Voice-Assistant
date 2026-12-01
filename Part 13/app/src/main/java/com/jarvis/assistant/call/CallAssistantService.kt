package com.jarvis.assistant.call

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.provider.ContactsContract
import android.telecom.TelecomManager
import android.util.Base64
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.assistant.ai.AiClient
import com.jarvis.assistant.ai.AiMessage
import com.jarvis.assistant.ai.AiProvider
import com.jarvis.assistant.ai.AiSettings
import com.jarvis.assistant.ai.ChatEngine
import com.jarvis.assistant.ai.ChatNotifier
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.pro.PhoneLink
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.ByteArrayOutputStream

/**
 * Answers a call for the user while a "Now I am ..." option is selected:
 *  1. accepts the call, 2. the persona asks the user's question, 3. listens to the caller,
 *  4. works out the language and the reason, 5. tells the caller (in the caller's language) what the user is doing,
 *  6. hangs up and sends the user the reason (phone + PC notification) and saves it in the call log.
 * Test mode (from Settings) runs the same flow without a real call.
 */
class CallAssistantService : Service() {

    companion object {
        const val EXTRA_NUMBER = "number"
        const val EXTRA_TEST = "test"
        private const val CHANNEL = "jarvis_call_assistant"
        @Volatile var busy = false

        fun start(context: Context, number: String, test: Boolean) {
            val i = Intent(context.applicationContext, CallAssistantService::class.java).putExtra(EXTRA_NUMBER, number).putExtra(EXTRA_TEST, test)
            try { ContextCompat.startForegroundService(context.applicationContext, i) } catch (e: Exception) { }
        }

        fun hasCallPermissions(c: Context): Boolean = listOf(
            Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_CALL_LOG, Manifest.permission.ANSWER_PHONE_CALLS, Manifest.permission.RECORD_AUDIO
        ).all { ContextCompat.checkSelfPermission(c, it) == PackageManager.PERMISSION_GRANTED }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (nm.getNotificationChannel(CHANNEL) == null) nm.createNotificationChannel(NotificationChannel(CHANNEL, "Call assistant", NotificationManager.IMPORTANCE_LOW))
        }
        val n: Notification = NotificationCompat.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_mic_jarvis)
            .setContentTitle("Jarvis is answering a call").setOngoing(true).setPriority(NotificationCompat.PRIORITY_LOW).build()
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(4712, n, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            else startForeground(4712, n)
        } catch (e: Exception) { stopSelf(); return START_NOT_STICKY }
        if (busy) { stopSelf(); return START_NOT_STICKY }
        busy = true
        val number = intent?.getStringExtra(EXTRA_NUMBER).orEmpty()
        val test = intent?.getBooleanExtra(EXTRA_TEST, false) ?: false
        scope.launch {
            try { handle(number, test) } catch (e: Exception) { /* never crash the phone */ } finally { busy = false; stopSelf() }
        }
        return START_NOT_STICKY
    }

    // ------------------------------------------------------------------------------------------ flow
    private suspend fun handle(number: String, test: Boolean) {
        val ctx: Context = this
        val status = CallAssistantStore.selected(ctx) ?: "busy"
        val question = CallAssistantStore.question(ctx)
        val prefs = JarvisApp.instance.preferences
        val persona = CustomPersonas.find(ctx, prefs.personality)
        val voice = persona?.voice ?: prefs.voice
        val style = persona?.tone.orEmpty()
        val pitch = persona?.pitchHz?.toFloat() ?: 0f
        val speed = when (persona?.pace) { "slow" -> 0.92f; "fast" -> 1.1f; else -> 1f }
        val name = if (test) "Test caller" else nameFor(number)
        val audio = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val telecom = getSystemService(Context.TELECOM_SERVICE) as TelecomManager

        if (!test) {
            delay(800)
            try { telecom.acceptRingingCall() } catch (e: SecurityException) { return } catch (e: Exception) { return }
            delay(1200)
            @Suppress("DEPRECATION") try { audio.isSpeakerphoneOn = true } catch (e: Exception) { }
        }
        val user = prefs.userName
        GeminiTts.speak(ctx, "Hello, I am the assistant of $user. $question", voice, style, pitch, speed, null)

        val wav = recordCaller(audio)
        var language = ""
        var reason = ""
        var reply = ""
        if (wav != null && AiSettings.key(ctx, AiProvider.GEMINI).isNotEmpty()) {
            val system = ChatEngine.personaBlock(ctx) + "\n" + """
You are answering a phone call for $user, who is currently: $status. The caller was asked: "$question".
Listen to the audio and answer ONLY with JSON (no markdown):
{"language":"<English name of the language the caller spoke, e.g. Bengali>","transcript":"<what the caller said>","reason":"<one short English sentence: who they are and why they call, or 'no answer heard'>","reply":"<what you say to the caller, in the CALLER'S language, 2 short sentences: say that $user is $status right now, thank them, and that you will pass on their message. If nothing was heard, ask them to call again later.>"}
""".trimIndent()
            val r = AiClient.chat(ctx, system, listOf(AiMessage("user", "Caller audio:", audioBase64 = Base64.encodeToString(wav, Base64.NO_WRAP))), AiProvider.GEMINI, strong = false)
            if (r.ok) {
                try {
                    val o = JSONObject(r.text!!.trim().removePrefix("```json").removePrefix("```").removeSuffix("```").trim())
                    language = o.optString("language"); reason = o.optString("reason"); reply = o.optString("reply")
                } catch (e: Exception) { reply = r.text!!.take(300) }
            }
        }
        if (reply.isBlank()) reply = "Sorry, $user is $status right now. Please call again later."
        if (reason.isBlank()) reason = if (wav == null) "Could not hear the caller (phone blocks call audio)" else "no answer heard"
        GeminiTts.speak(ctx, reply, voice, style, pitch, speed, language.ifBlank { null })

        if (!test) {
            delay(500)
            @Suppress("DEPRECATION") try { audio.isSpeakerphoneOn = false } catch (e: Exception) { }
            try { telecom.endCall() } catch (e: Exception) { }
        }
        CallAssistantStore.addLog(ctx, CallAssistantStore.LogEntry(System.currentTimeMillis(), name, status, reason, language))
        val text = "$name called while you were $status.\nReason: $reason" + if (language.isNotBlank()) "\nLanguage: $language" else ""
        ChatNotifier.show(ctx, "Call handled by Jarvis", text, onlyInBackground = false)
        if (PhoneLink.isConfigured(ctx)) PhoneLink.call(ctx, "/notify", JSONObject().put("title", "Call handled by Jarvis").put("text", text), 10L)
    }

    private fun nameFor(number: String): String {
        if (number.isBlank()) return "Unknown number"
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) return number
        return try {
            contentResolver.query(Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(number)), arrayOf(ContactsContract.PhoneLookup.DISPLAY_NAME), null, null, null)
                ?.use { if (it.moveToFirst()) it.getString(0) else number } ?: number
        } catch (e: Exception) { number }
    }

    /** Records up to 12 s (stops 1.4 s after the caller stops talking). Returns a WAV file or null when nothing could be recorded. */
    private suspend fun recordCaller(audio: AudioManager): ByteArray? {
        val rate = 16000
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (min <= 0 || ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return null
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, min * 4)
        } catch (e: Exception) { return null }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return null }
        val pcm = ByteArrayOutputStream()
        val buf = ByteArray(3200)
        var heardSpeech = false
        var quiet = 0
        var loudest = 0.0
        val started = System.currentTimeMillis()
        rec.startRecording()
        try {
            while (System.currentTimeMillis() - started < 12_000) {
                val n = rec.read(buf, 0, buf.size)
                if (n <= 0) { delay(10); continue }
                pcm.write(buf, 0, n)
                var e = 0.0
                var i = 0
                while (i + 1 < n) { val v = ((buf[i + 1].toInt() shl 8) or (buf[i].toInt() and 0xFF)).toShort().toDouble(); e += v * v; i += 2 }
                val rms = Math.sqrt(e / (n / 2))
                if (rms > loudest) loudest = rms
                if (rms > 600) { heardSpeech = true; quiet = 0 } else quiet++
                if (heardSpeech && quiet > 14) break                      // about 1.4 s of silence after speech
                if (!heardSpeech && System.currentTimeMillis() - started > 7_000) break
            }
        } finally { rec.stop(); rec.release() }
        if (!heardSpeech || loudest < 300) return null                    // silence: the phone gave us nothing to listen to
        val data = pcm.toByteArray()
        val out = ByteArrayOutputStream()
        fun le(v: Int, bytes: Int) { for (b in 0 until bytes) out.write((v shr (8 * b)) and 0xFF) }
        out.write("RIFF".toByteArray()); le(36 + data.size, 4); out.write("WAVEfmt ".toByteArray()); le(16, 4); le(1, 2); le(1, 2)
        le(rate, 4); le(rate * 2, 4); le(2, 2); le(16, 2); out.write("data".toByteArray()); le(data.size, 4); out.write(data)
        return out.toByteArray()
    }
}
