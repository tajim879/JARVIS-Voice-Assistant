package com.jarvis.assistant.ai

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.jarvis.assistant.R
import com.jarvis.assistant.ui.home.MainActivity
import kotlinx.coroutines.launch

/** Push notification for chat replies (shown only while the app is in the background). */
object ChatNotifier {
    private const val CHANNEL = "jarvis_chat_replies"
    private var counter = 3000

    fun ensureChannel(context: Context) {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (nm.getNotificationChannel(CHANNEL) == null) {
                nm.createNotificationChannel(
                    NotificationChannel(CHANNEL, "Jarvis replies", NotificationManager.IMPORTANCE_HIGH)
                        .apply { description = "Answers from Jarvis chat and from your PC" }
                )
            }
        }
    }

    fun show(context: Context, title: String, text: String, onlyInBackground: Boolean = true) {
        val app = context.applicationContext
        // Part 13: the paired PC gets the same push notification.
        if (title != "Call handled by Jarvis" && com.jarvis.assistant.pro.PhoneLink.isConfigured(app)) {
            com.jarvis.assistant.JarvisApp.instance.appScope.launch {
                com.jarvis.assistant.pro.PhoneLink.call(app, "/notify", org.json.JSONObject().put("title", title).put("text", text.take(500)), 10L)
            }
        }
        if (onlyInBackground && com.jarvis.assistant.JarvisApp.isAppForeground.value) return
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(app, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) return
        ensureChannel(app)
        val open = PendingIntent.getActivity(
            app, 0, Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val n = NotificationCompat.Builder(app, CHANNEL)
            .setSmallIcon(R.drawable.ic_mic_jarvis)
            .setContentTitle(title)
            .setContentText(if (com.jarvis.assistant.ui.part12.AppLock.privacyMode(app)) "New message (privacy mode)" else text.take(120))
            .setStyle(if (com.jarvis.assistant.ui.part12.AppLock.privacyMode(app)) null else NotificationCompat.BigTextStyle().bigText(text.take(1200)))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .build()
        try { NotificationManagerCompat.from(app).notify(counter++, n) } catch (e: SecurityException) {}
    }
}
