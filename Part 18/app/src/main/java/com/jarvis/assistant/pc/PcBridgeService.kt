package com.jarvis.assistant.pc

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.jarvis.assistant.ai.AiClient
import com.jarvis.assistant.ai.AiMessage
import com.jarvis.assistant.ai.AiSettings
import com.jarvis.assistant.ai.ChatNotifier
import com.jarvis.assistant.ai.SystemKnowledge
import com.jarvis.assistant.pro.PhoneLink
import com.jarvis.assistant.R
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * Keeps the phone <-> PC link alive in the background (starts with the phone and with the app).
 * PC -> phone: long-polls the PC agent, shows PC messages as notifications and answers "Ask Jarvis" questions.
 * Phone -> PC: the normal tools (run command, files, plugins) keep working through PhoneLink.
 */
class PcBridgeService : Service() {

    companion object {
        private const val CHANNEL = "jarvis_pc_bridge"
        private const val NOTIF_ID = 4711

        fun start(context: Context) {
            if (!PhoneLink.isConfigured(context)) return
            try {
                val i = Intent(context.applicationContext, PcBridgeService::class.java)
                if (Build.VERSION.SDK_INT >= 26) context.applicationContext.startForegroundService(i)
                else context.applicationContext.startService(i)
            } catch (e: Exception) { /* background start can be refused by the OS; the app retries when opened */ }
        }

        fun stop(context: Context) {
            context.applicationContext.stopService(Intent(context.applicationContext, PcBridgeService::class.java))
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var loop: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIF_ID, buildNotification("Waiting for your PC"))
        if (loop?.isActive != true) loop = scope.launch { pollLoop() }
        return START_STICKY
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private fun buildNotification(text: String): Notification {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (nm.getNotificationChannel(CHANNEL) == null) {
                nm.createNotificationChannel(NotificationChannel(CHANNEL, "PC Control link", NotificationManager.IMPORTANCE_MIN))
            }
        }
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_mic_jarvis)
            .setContentTitle("JARVIS PC Control")
            .setContentText(text)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .build()
    }

    private fun updateNotification(text: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID, buildNotification(text))
    }

    private suspend fun pollLoop() {
        var after = 0
        var lastState = ""
        while (scope.isActive) {
            if (!PhoneLink.isConfigured(this)) { stopSelf(); return }
            val reply = PhoneLink.call(this, "/poll", JSONObject().put("after", after).put("wait", 20), 40L)
            if (!reply.ok) {
                if (lastState != "off") { updateNotification("PC not reachable, retrying"); lastState = "off" }
                delay(6000)
                continue
            }
            if (lastState != "on") {
                updateNotification("Connected to " + PhoneLink.pcName(this).ifEmpty { "your PC" }); lastState = "on"
                com.jarvis.assistant.call.StatusSync.pushToPc(this)       // let the PC window show the current options
            }
            try {
                val arr = JSONObject(reply.text).optJSONArray("messages") ?: continue
                for (i in 0 until arr.length()) {
                    val m = arr.getJSONObject(i)
                    after = maxOf(after, m.optInt("id"))
                    handle(m.optInt("id"), m.optString("kind"), m.optString("text"))
                }
            } catch (e: Exception) { delay(2000) }
        }
    }

    private suspend fun handle(id: Int, kind: String, text: String) {
        if (kind == "status") {                       // PC window tapped a "Now I am ..." option
            com.jarvis.assistant.call.CallAssistantStore.toggle(this, text)
            return
        }
        if (kind == "ask") {
            val r = AiClient.chat(
                this, SystemKnowledge.build(this) + "\nThe question below comes from the user's PC. Answer briefly and clearly.",
                listOf(AiMessage("user", text))
            )
            val answer = r.text ?: ("Could not answer: " + (r.error ?: "unknown error") +
                if (!AiSettings.isReady(this)) "" else "")
            PhoneLink.call(this, "/reply", JSONObject().put("to", id).put("text", answer), 20L)
            ChatNotifier.show(this, "PC asked Jarvis", text.take(80) + "\n\n" + answer)
        } else {
            ChatNotifier.show(this, "Message from your PC", text, onlyInBackground = false)
        }
    }
}
