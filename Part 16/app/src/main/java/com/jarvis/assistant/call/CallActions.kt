package com.jarvis.assistant.call

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.telephony.SmsManager
import androidx.core.content.ContextCompat
import com.jarvis.assistant.ai.ChatNotifier
import com.jarvis.assistant.pro.PhoneLink
import kotlinx.coroutines.runBlocking
import org.json.JSONObject

/** Things both call paths need (the call-screening service and the watcher): one claim per call, SMS, notification + log. */
object CallActions {
    private var claimedNumber = ""
    private var claimedAt = 0L

    /** True for the first path that asks about this call; the other path then leaves it alone. */
    @Synchronized
    fun claim(number: String): Boolean {
        val now = System.currentTimeMillis()
        if (now - claimedAt < 25_000 && number == claimedNumber) return false
        claimedNumber = number; claimedAt = now
        return true
    }

    @Suppress("DEPRECATION")
    fun sendSms(c: Context, number: String, text: String): Boolean {
        if (number.isBlank()) { CallAssistantStore.trace(c, "SMS not sent: hidden number"); return false }
        if (ContextCompat.checkSelfPermission(c, Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED) { CallAssistantStore.trace(c, "SMS not sent: SEND_SMS permission missing"); return false }
        return try {
            val sm = if (Build.VERSION.SDK_INT >= 31) c.getSystemService(SmsManager::class.java) else SmsManager.getDefault()
            sm.sendMultipartTextMessage(number, null, sm.divideMessage(text), null, null)
            CallAssistantStore.trace(c, "SMS sent to the caller"); true
        } catch (e: Exception) { CallAssistantStore.trace(c, "SMS failed: " + e.javaClass.simpleName); false }
    }

    fun smsText(c: Context, status: String): String {
        val user = com.jarvis.assistant.JarvisApp.instance.preferences.userName
        return if (status == CallAssistantStore.NOTHING) "Sorry, $user cannot take your call right now. Please leave a message or call again later. (Jarvis assistant)"
        else "Sorry, $user is $status right now and cannot take calls. Please call later or send a message. (Jarvis assistant)"
    }

    fun record(c: Context, name: String, status: String, reason: String, language: String, number: String) {
        CallAssistantStore.addLog(c, CallAssistantStore.LogEntry(System.currentTimeMillis(), name.ifBlank { number }, status, reason, language))
        val text = (if (status == CallAssistantStore.NOTHING) "$name called." else "$name called while you were $status.") + "\nMessage: $reason" + if (language.isNotBlank()) "\nLanguage: $language" else ""
        val fwd = CallAssistantStore.forwardNumber(c)
        if (fwd.isNotBlank()) sendSms(c, fwd, "JARVIS: " + text.replace("\n", " | "))      // forward the caller's message as a text
        com.jarvis.assistant.ai.ActivityLog.add(c, "Call from " + name.ifBlank { number } + " handled (" + status + ")")
        ChatNotifier.show(c, "Call handled by Jarvis", text, onlyInBackground = false)
        if (PhoneLink.isConfigured(c)) runBlocking { PhoneLink.call(c, "/notify", JSONObject().put("title", "Call handled by Jarvis").put("text", text), 10L) }
        CallAssistantStore.trace(c, "done: notification sent and saved in the call log")
    }
}
