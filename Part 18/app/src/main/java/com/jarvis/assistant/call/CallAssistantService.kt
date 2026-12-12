package com.jarvis.assistant.call

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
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
import android.telephony.SmsManager
import android.telephony.TelephonyManager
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
 * Part 14 call assistant. ONE service with two jobs:
 *  - WATCH: stays alive (foreground, microphone type, started while the app is open) and listens for incoming calls itself,
 *    so Android 12-14 background-start rules cannot block it.
 *  - HANDLE: the flow for one call: accept, ask the question, listen, work out language + reason, answer in the caller's
 *    language, hang up, notify the user (phone + PC), write the log. In "sms" mode it declines the call and texts instead.
 * Every step is written to a trace that the Call Assistant screen shows, so a failing step is visible.
 */
class CallAssistantService : Service() {

    companion object {
        const val EXTRA_NUMBER = "number"
        const val EXTRA_TEST = "test"
        const val ACTION_WATCH = "com.jarvis.assistant.CALL_WATCH"
        private const val CHANNEL = "jarvis_call_assistant"
        @Volatile var busy = false
        @Volatile var watching = false

        /** Call this while the app is on screen (Settings screen / app start). */
        fun startWatch(context: Context) {
            if (!CallAssistantStore.isEnabled(context)) return
            val i = Intent(context.applicationContext, CallAssistantService::class.java).setAction(ACTION_WATCH)
            try { ContextCompat.startForegroundService(context.applicationContext, i) } catch (e: Exception) { CallAssistantStore.trace(context, "cannot start watcher: " + e.message) }
        }

        /** Makes (or loads) the opening-question audio ahead of time, so the first words come out the instant a call is answered. */
        fun prewarm(context: Context) {
            val app = context.applicationContext
            if (!CallAssistantStore.isEnabled(app)) return
            JarvisApp.instance.appScope.launch {
                try {
                    val prefs = JarvisApp.instance.preferences
                    val persona = CustomPersonas.find(app, prefs.personality)
                    GeminiTts.prepare(app, "Hello, I am the assistant of " + prefs.userName + ". " + CallAssistantStore.question(app), persona?.voice ?: prefs.voice, persona?.tone.orEmpty())
                } catch (e: Exception) { }
            }
        }

        fun stopWatch(context: Context) { context.applicationContext.stopService(Intent(context.applicationContext, CallAssistantService::class.java)) }

        fun start(context: Context, number: String, test: Boolean) {
            val i = Intent(context.applicationContext, CallAssistantService::class.java).putExtra(EXTRA_NUMBER, number).putExtra(EXTRA_TEST, test)
            try { ContextCompat.startForegroundService(context.applicationContext, i) } catch (e: Exception) { CallAssistantStore.trace(context, "cannot start service: " + e.message) }
        }

        fun hasCallPermissions(c: Context): Boolean = missingPermissions(c).isEmpty()

        fun missingPermissions(c: Context): List<String> = listOf(
            Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_CALL_LOG, Manifest.permission.ANSWER_PHONE_CALLS, Manifest.permission.RECORD_AUDIO
        ).filter { ContextCompat.checkSelfPermission(c, it) != PackageManager.PERMISSION_GRANTED }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var receiver: BroadcastReceiver? = null
    private var lastNumber = ""
    private var lastAt = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    private fun foreground(text: String) {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (nm.getNotificationChannel(CHANNEL) == null) nm.createNotificationChannel(NotificationChannel(CHANNEL, "Call assistant", NotificationManager.IMPORTANCE_LOW))
        }
        val n: Notification = NotificationCompat.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_mic_jarvis)
            .setContentTitle("Jarvis Call Assistant").setContentText(text).setOngoing(true).setPriority(NotificationCompat.PRIORITY_LOW).build()
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(4712, n, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE) else startForeground(4712, n)
        } catch (e: Exception) { CallAssistantStore.trace(this, "startForeground refused: " + e.message) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_WATCH) {
            foreground(if (CallAssistantStore.selected(this) == null) "On. No option selected: calls ring you." else "On. Now I am: " + CallAssistantStore.selected(this))
            registerWatcher()
            return START_STICKY
        }
        foreground("Answering a call")
        val number = intent?.getStringExtra(EXTRA_NUMBER).orEmpty()
        val test = intent?.getBooleanExtra(EXTRA_TEST, false) ?: false
        launchHandle(number, test)
        return if (watching) START_STICKY else START_NOT_STICKY
    }

    private fun launchHandle(number: String, test: Boolean) {
        if (busy) { CallAssistantStore.trace(this, "already busy with another call"); if (!watching) stopSelf(); return }
        busy = true
        scope.launch {
            try { handle(number, test) }
            catch (e: Exception) { CallAssistantStore.trace(this@CallAssistantService, "FAILED: " + e.javaClass.simpleName + " " + (e.message ?: "")) }
            finally { busy = false; if (!watching) stopSelf() else foreground("On. Waiting for calls.") }
        }
    }

    @Suppress("DEPRECATION")
    private fun registerWatcher() {
        if (receiver != null) return
        receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                if (intent.getStringExtra(TelephonyManager.EXTRA_STATE) != TelephonyManager.EXTRA_STATE_RINGING) return
                val number = intent.getStringExtra(TelephonyManager.EXTRA_INCOMING_NUMBER).orEmpty()
                onRinging(number)
            }
        }
        registerReceiver(receiver, IntentFilter(TelephonyManager.ACTION_PHONE_STATE_CHANGED))
        watching = true
        CallAssistantStore.trace(this, "watcher running")
        prewarm(this)
    }

    /** Decides whether Jarvis answers. A blank number first waits for the second broadcast that carries the number. */
    private fun onRinging(number: String) {
        val app = applicationContext
        if (number.isBlank()) {
            scope.launch { delay(1500); if (System.currentTimeMillis() - lastAt > 3000) decide("") }
            return
        }
        decide(number)
    }

    private fun decide(number: String) {
        val app = applicationContext
        val now = System.currentTimeMillis()
        if (number.isNotBlank() && number == lastNumber && now - lastAt < 30_000) return
        lastNumber = number; lastAt = now
        val shown = number.ifBlank { "hidden number" }
        if (!CallAssistantStore.isEnabled(app)) { CallAssistantStore.trace(app, "ringing $shown: assistant is switched off"); return }
        val sel = CallAssistantStore.selected(app)
        if (sel == null) { CallAssistantStore.trace(app, "ringing $shown: no \"Now I am\" option selected, call rings you"); return }
        if (number.isNotBlank() && CallAssistantStore.isFavorite(app, number)) { CallAssistantStore.trace(app, "ringing $shown: favorite number, rings you directly"); return }
        val missing = missingPermissions(app)
        if (missing.isNotEmpty()) { CallAssistantStore.trace(app, "ringing $shown: missing permission " + missing.joinToString { it.substringAfterLast('.') }); return }
        if (!CallActions.claim(number)) { CallAssistantStore.trace(app, "ringing $shown: already handled by call screening"); return }
        CallAssistantStore.trace(app, "ringing $shown: Jarvis answers (you are: $sel)")
        launchHandle(number, false)
    }

    override fun onDestroy() {
        try { receiver?.let { unregisterReceiver(it) } } catch (e: Exception) { }
        receiver = null; watching = false
        super.onDestroy()
    }

    // ------------------------------------------------------------------------------------------ the flow for one call
    private suspend fun handle(number: String, test: Boolean) {
        val ctx: Context = this
        val status = CallAssistantStore.selected(ctx) ?: CallAssistantStore.NOTHING
        val takeMessage = status == CallAssistantStore.NOTHING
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
        val user = prefs.userName
        val smsOnly = CallAssistantStore.mode(ctx) == "sms"
        fun t(m: String) = CallAssistantStore.trace(ctx, m)

        if (smsOnly && !test) {
            t("SMS mode: declining the call")
            try { telecom.endCall(); t("call declined") } catch (e: Exception) { t("could not decline the call: " + e.javaClass.simpleName) }
            val sent = sendSms(number, CallActions.smsText(ctx, status))
            finish(ctx, name, status, "SMS mode: " + if (sent) "text message sent" else "text message could not be sent", "", number)
            return
        }

        // The opening question is made while the phone is still ringing, so it plays the moment the call is picked up.
        t("preparing the question")
        val greeting = "Hello, I am the assistant of $user. $question"
        val greetPcm = GeminiTts.prepare(ctx, greeting, voice, style)
        t(if (greetPcm != null) "question audio ready" else "question audio not ready: using the phone's voice")
        if (!test) {
            delay(250)
            try { telecom.acceptRingingCall(); t("call accepted") } catch (e: SecurityException) { t("cannot accept: ANSWER_PHONE_CALLS refused"); return } catch (e: Exception) { t("cannot accept: " + e.javaClass.simpleName); return }
            delay(450)
            @Suppress("DEPRECATION") try { audio.isSpeakerphoneOn = true; t("speaker on") } catch (e: Exception) { t("speaker could not be turned on") }
        }
        t("asking the question")
        GeminiTts.speakPrepared(ctx, greetPcm, greeting, pitch, speed, null)

        t("listening to the caller")
        val wav = recordCaller()
        t(if (wav == null) "heard nothing (the phone blocks the microphone during calls, or the caller was silent)" else "heard the caller (" + wav.size / 1024 + " KB)")
        var language = ""
        var reason = ""
        var reply = ""
        if (wav != null && AiSettings.key(ctx, AiProvider.GEMINI).isNotEmpty()) {
            val system = ChatEngine.personaBlock(ctx) + "\n" + """
You are answering a phone call for $user, ${if (takeMessage) "who cannot take calls right now (do NOT say what they are doing)" else "who is currently: $status"}. The caller was asked: "$question".
Listen to the audio and answer ONLY with JSON (no markdown):
{"language":"<English name of the language the caller spoke, e.g. Bengali>","transcript":"<what the caller said>","reason":"<one short English sentence: who they are and why they call, or 'no answer heard'>","reply":"<what you say to the caller, in the CALLER'S language, 2 short sentences: ${if (takeMessage) "say that $user cannot take the call right now" else "say that $user is $status right now"}, thank them, and say you will pass their message on. If nothing was heard, ask them to call again later.>"}
""".trimIndent()
            val r = AiClient.chat(ctx, system, listOf(AiMessage("user", "Caller audio:", audioBase64 = Base64.encodeToString(wav, Base64.NO_WRAP))), AiProvider.GEMINI, strong = false)
            if (r.ok) {
                try {
                    val o = JSONObject(r.text!!.trim().removePrefix("```json").removePrefix("```").removeSuffix("```").trim())
                    language = o.optString("language"); reason = o.optString("reason"); reply = o.optString("reply")
                    t("understood: $language / $reason")
                } catch (e: Exception) { reply = r.text!!.take(300); t("AI answer was not JSON, used as text") }
            } else t("AI failed: " + r.error)
        } else if (wav != null) t("no Gemini key: cannot understand the caller (add it in Settings > AI Providers)")
        if (reply.isBlank()) reply = if (takeMessage) "Sorry, $user cannot take your call right now. Please call again later." else "Sorry, $user is $status right now. Please call again later."
        if (reason.isBlank()) reason = if (wav == null) "Could not hear the caller" else "no answer heard"
        t("answering the caller")
        GeminiTts.speak(ctx, reply, voice, style, pitch, speed, language.ifBlank { null })

        var extra = ""
        if (!test) {
            delay(500)
            @Suppress("DEPRECATION") try { audio.isSpeakerphoneOn = false } catch (e: Exception) { }
            try { telecom.endCall(); t("call ended") } catch (e: Exception) { t("could not end the call: " + e.javaClass.simpleName) }
            if (wav == null && CallAssistantStore.smsFallback(ctx)) {
                val sent = sendSms(number, CallActions.smsText(ctx, status))
                extra = if (sent) " (text message sent to the caller)" else ""
            }
        }
        finish(ctx, name, status, reason + extra, language, number)
    }

    private fun finish(ctx: Context, name: String, status: String, reason: String, language: String, number: String) {
        CallAssistantStore.addLog(ctx, CallAssistantStore.LogEntry(System.currentTimeMillis(), name.ifBlank { number }, status, reason, language))
        val text = (if (status == CallAssistantStore.NOTHING) "$name called." else "$name called while you were $status.") + "\nMessage: $reason" + if (language.isNotBlank()) "\nLanguage: $language" else ""
        val fwd = CallAssistantStore.forwardNumber(ctx)
        if (fwd.isNotBlank()) sendSms(fwd, "JARVIS: " + text.replace("\n", " | "))
        ChatNotifier.show(ctx, "Call handled by Jarvis", text, onlyInBackground = false)
        if (PhoneLink.isConfigured(ctx)) kotlinx.coroutines.runBlocking { PhoneLink.call(ctx, "/notify", JSONObject().put("title", "Call handled by Jarvis").put("text", text), 10L) }
        CallAssistantStore.trace(ctx, "done: notification sent and saved in the call log")
    }

    @Suppress("DEPRECATION")
    private fun sendSms(number: String, text: String): Boolean {
        if (number.isBlank() || ContextCompat.checkSelfPermission(this, Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) {
            CallAssistantStore.trace(this, "SMS not sent: " + if (number.isBlank()) "hidden number" else "SEND_SMS permission missing"); return false
        }
        return try {
            val sm = if (Build.VERSION.SDK_INT >= 31) getSystemService(SmsManager::class.java) else SmsManager.getDefault()
            sm.sendMultipartTextMessage(number, null, sm.divideMessage(text), null, null)
            CallAssistantStore.trace(this, "SMS sent to the caller"); true
        } catch (e: Exception) { CallAssistantStore.trace(this, "SMS failed: " + e.javaClass.simpleName); false }
    }

    private fun nameFor(number: String): String {
        if (number.isBlank()) return "Hidden number"
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) return number
        return try {
            contentResolver.query(Uri.withAppendedPath(ContactsContract.PhoneLookup.CONTENT_FILTER_URI, Uri.encode(number)), arrayOf(ContactsContract.PhoneLookup.DISPLAY_NAME), null, null, null)
                ?.use { if (it.moveToFirst()) it.getString(0) else number } ?: number
        } catch (e: Exception) { number }
    }

    /** Records up to 12 s (stops 1.4 s after the caller stops talking). Returns a WAV file or null when nothing could be recorded. */
    private suspend fun recordCaller(): ByteArray? {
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
                if (heardSpeech && quiet > 14) break
                if (!heardSpeech && System.currentTimeMillis() - started > 7_000) break
            }
        } finally { rec.stop(); rec.release() }
        if (!heardSpeech || loudest < 300) return null
        val data = pcm.toByteArray()
        val out = ByteArrayOutputStream()
        fun le(v: Int, bytes: Int) { for (b in 0 until bytes) out.write((v shr (8 * b)) and 0xFF) }
        out.write("RIFF".toByteArray()); le(36 + data.size, 4); out.write("WAVEfmt ".toByteArray()); le(16, 4); le(1, 2); le(1, 2)
        le(rate, 4); le(rate * 2, 4); le(2, 2); le(16, 2); out.write("data".toByteArray()); le(data.size, 4); out.write(data)
        return out.toByteArray()
    }
}
