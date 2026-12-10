package com.jarvis.assistant.pro

import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.R
import com.jarvis.assistant.ai.AiClient
import com.jarvis.assistant.ai.AiMessage
import com.jarvis.assistant.ai.AiProvider
import com.jarvis.assistant.ai.AiSettings
import com.jarvis.assistant.ai.ChatNotifier
import com.jarvis.assistant.background.JarvisConversationService
import com.jarvis.assistant.ui.home.MainActivity
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Part 16: a scheduled TASK is anything Jarvis can do (call someone, play a song, send a WhatsApp message, open an app, ...).
 * At the time the alarm fires, JARVIS opens (the overlay permission lets Android start it from the background), starts a session
 * and tells itself the task, so every normal tool is available. A notification is posted as well in case Android blocks the start.
 */
object ScheduledTaskLauncher {
    const val EXTRA_TASK = "jarvis_scheduled_task"
    private const val CHANNEL = "jarvis_scheduled_tasks"

    fun launch(context: Context, task: String) {
        val app = context.applicationContext
        val i = Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(EXTRA_TASK, task)
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (nm.getNotificationChannel(CHANNEL) == null) nm.createNotificationChannel(NotificationChannel(CHANNEL, "Scheduled tasks", NotificationManager.IMPORTANCE_HIGH))
        }
        val pi = PendingIntent.getActivity(app, task.hashCode(), i, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(app, CHANNEL).setSmallIcon(R.drawable.ic_mic_jarvis)
            .setContentTitle("Scheduled task").setContentText(task.take(120)).setStyle(NotificationCompat.BigTextStyle().bigText(task))
            .setContentIntent(pi).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).setCategory(NotificationCompat.CATEGORY_ALARM)
            .setFullScreenIntent(pi, true).build()
        try { (app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).notify(("task" + task).hashCode(), n) } catch (e: Exception) { }
        try { app.startActivity(i) } catch (e: Exception) { /* the notification above is the fallback */ }
        com.jarvis.assistant.ai.ActivityLog.add(app, "Scheduled task started: " + task.take(80))
    }

    /** Called by MainActivity when it was opened for a task. */
    fun run(activity: Activity, task: String) {
        val scope = (activity as? androidx.appcompat.app.AppCompatActivity)?.lifecycleScope ?: return
        scope.launch {
            val hasGemini = AiSettings.key(activity, AiProvider.GEMINI).isNotEmpty()
            if (!hasGemini) {            // no live voice possible: still do the thinking part and report it
                val r = AiClient.chat(activity, "You are JARVIS. A scheduled task is due. Do what can be done by text (answer, research, plan) and report briefly.", listOf(AiMessage("user", task)))
                ChatNotifier.show(activity, "Scheduled task", task + "\n\n" + (r.text ?: r.error ?: ""), onlyInBackground = false)
                return@launch
            }
            if (!JarvisConversationService.isServiceRunning() || !JarvisConversationService.isSessionOn.value) {
                try { ContextCompat.startForegroundService(activity, Intent(activity, JarvisConversationService::class.java).setAction(JarvisConversationService.ACTION_START_CONVERSATION)) } catch (e: Exception) { }
            }
            val ready = withTimeoutOrNull(25_000L) { JarvisConversationService.isSessionOn.first { it } }
            if (ready != true) { ChatNotifier.show(activity, "Scheduled task could not start", task, onlyInBackground = false); return@launch }
            delay(2500)
            JarvisConversationService.sendTextMessage("[SCHEDULED TASK - the time has come. Do it now using your tools, then tell me in one short sentence what you did.] " + task)
        }
    }
}
