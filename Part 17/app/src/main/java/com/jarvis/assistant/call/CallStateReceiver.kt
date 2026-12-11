package com.jarvis.assistant.call

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.telephony.TelephonyManager

/** Looks at every incoming call: favorites and "no option selected" ring the user; otherwise Jarvis answers. */
class CallStateReceiver : BroadcastReceiver() {

    companion object {
        private var lastNumber = ""
        private var lastAt = 0L
    }

    @Suppress("DEPRECATION")
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != TelephonyManager.ACTION_PHONE_STATE_CHANGED) return
        if (intent.getStringExtra(TelephonyManager.EXTRA_STATE) != TelephonyManager.EXTRA_STATE_RINGING) return
        val number = intent.getStringExtra(TelephonyManager.EXTRA_INCOMING_NUMBER).orEmpty()
        if (number.isBlank()) return                                   // the system sends a second broadcast that has the number
        val app = context.applicationContext
        if (!CallAssistantStore.isEnabled(app)) return
        if (CallAssistantStore.selected(app) == null) return           // no option selected: the call comes to the user
        if (CallAssistantStore.isFavorite(app, number)) return         // favorite: rings directly, no question
        if (!CallAssistantService.hasCallPermissions(app)) { CallAssistantStore.trace(app, "ringing: missing call permissions"); return }
        if (CallAssistantService.watching) return                     // the watcher service handles it
        val now = System.currentTimeMillis()
        if (number == lastNumber && now - lastAt < 30_000) return      // already handled this ring
        lastNumber = number; lastAt = now
        CallAssistantStore.trace(app, "ringing $number: watcher was not running, starting the service")
        CallAssistantService.start(app, number, false)
    }
}
