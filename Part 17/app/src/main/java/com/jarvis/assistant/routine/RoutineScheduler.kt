package com.jarvis.assistant.routine

import android.app.AlarmManager
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import com.jarvis.assistant.ai.ChatNotifier
import java.util.Calendar

/** Sets one alarm per routine event (silent start / silent end / next reminder) and applies it when it fires. */
object RoutineScheduler {
    const val ACTION = "com.jarvis.assistant.ROUTINE_FIRE"
    private const val EXTRA_ID = "rid"
    private const val EXTRA_PART = "part"          // "start" | "end" | "remind"
    private const val PREFS = "jarvis_routine_state"

    private fun pi(c: Context, id: String, part: String): PendingIntent {
        val i = Intent(c, RoutineReceiver::class.java).setAction(ACTION).setData(Uri.parse("jarvis://routine/$id/$part"))
            .putExtra(EXTRA_ID, id).putExtra(EXTRA_PART, part)
        return PendingIntent.getBroadcast(c, (id + part).hashCode(), i, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    private fun setAlarm(c: Context, at: Long, p: PendingIntent) {
        val am = c.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val exact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms()
        try {
            if (exact) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, p) else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, p)
        } catch (e: SecurityException) { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, p) }
    }

    fun cancel(c: Context, id: String) {
        val am = c.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        for (part in listOf("start", "end", "remind")) am.cancel(pi(c, id, part))
    }

    fun rescheduleAll(c: Context) {
        val app = c.applicationContext
        val now = System.currentTimeMillis()
        val list = RoutineStore.load(app)
        for (r in list) {
            cancel(app, r.id)
            if (!r.enabled || r.days.isEmpty()) continue
            if (r.kind == "silent") {
                nextDaily(r.days, r.start, now)?.let { setAlarm(app, it, pi(app, r.id, "start")) }
                // the end is the next time r.end happens on/after the start day
                nextDaily(allDaysAfter(r), r.end, now)?.let { setAlarm(app, it, pi(app, r.id, "end")) }
                if (isInsideNow(r, now)) apply(app, r, true)      // app opened inside the window: apply now
            } else {
                nextReminder(r, now)?.let { setAlarm(app, it, pi(app, r.id, "remind")) }
            }
        }
    }

    /** Days on which the end of the window falls: the same days, plus the next day when the window crosses midnight. */
    private fun allDaysAfter(r: Routine): Set<Int> =
        if (r.end <= r.start) r.days.map { if (it == 7) 1 else it + 1 }.toSet() else r.days

    private fun nextDaily(days: Set<Int>, minute: Int, after: Long): Long? {
        for (add in 0..7) {
            val cal = Calendar.getInstance().apply {
                timeInMillis = after; add(Calendar.DAY_OF_YEAR, add)
                set(Calendar.HOUR_OF_DAY, minute / 60); set(Calendar.MINUTE, minute % 60); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
            }
            if (cal.timeInMillis > after && cal.get(Calendar.DAY_OF_WEEK) in days) return cal.timeInMillis
        }
        return null
    }

    private fun nextReminder(r: Routine, after: Long): Long? {
        for (add in 0..7) {
            val day = Calendar.getInstance().apply { timeInMillis = after; add(Calendar.DAY_OF_YEAR, add) }
            if (day.get(Calendar.DAY_OF_WEEK) !in r.days) continue
            val times = if (r.everyMin <= 0) listOf(r.start) else generateSequence(r.start) { it + r.everyMin }.takeWhile { it <= maxOf(r.end, r.start) }.toList()
            for (m in times) {
                val c = (day.clone() as Calendar).apply { set(Calendar.HOUR_OF_DAY, m / 60); set(Calendar.MINUTE, m % 60); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0) }
                if (c.timeInMillis > after) return c.timeInMillis
            }
        }
        return null
    }

    private fun isInsideNow(r: Routine, now: Long): Boolean {
        val cal = Calendar.getInstance().apply { timeInMillis = now }
        val min = cal.get(Calendar.HOUR_OF_DAY) * 60 + cal.get(Calendar.MINUTE)
        val dow = cal.get(Calendar.DAY_OF_WEEK)
        return if (r.end > r.start) dow in r.days && min >= r.start && min < r.end
        else (dow in r.days && min >= r.start) || (((if (dow == 1) 7 else dow - 1) in r.days) && min < r.end)
    }

    // ------------------------------------------------------------------ applying
    private fun state(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun hasPolicyAccess(c: Context): Boolean =
        (c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).isNotificationPolicyAccessGranted

    /** start=true: go silent (remember the old mode); start=false: restore the old mode. */
    @Suppress("DEPRECATION")
    fun apply(c: Context, r: Routine, start: Boolean) {
        val am = c.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val nm = c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val sp = state(c)
        try {
            if (start) {
                if (!sp.contains("active")) {
                    sp.edit().putString("active", r.id).putInt("ringer", am.ringerMode)
                        .putInt("filter", if (nm.isNotificationPolicyAccessGranted) nm.currentInterruptionFilter else NotificationManager.INTERRUPTION_FILTER_ALL).apply()
                }
                when (r.mode) {
                    "vibrate" -> am.ringerMode = AudioManager.RINGER_MODE_VIBRATE
                    "dnd" -> if (nm.isNotificationPolicyAccessGranted) nm.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_PRIORITY) else am.ringerMode = AudioManager.RINGER_MODE_VIBRATE
                    else -> am.ringerMode = if (nm.isNotificationPolicyAccessGranted) AudioManager.RINGER_MODE_SILENT else AudioManager.RINGER_MODE_VIBRATE
                }
            } else if (sp.contains("active") && sp.getString("active", "") == r.id) {
                if (nm.isNotificationPolicyAccessGranted) nm.setInterruptionFilter(sp.getInt("filter", NotificationManager.INTERRUPTION_FILTER_ALL))
                am.ringerMode = sp.getInt("ringer", AudioManager.RINGER_MODE_NORMAL)
                sp.edit().remove("active").remove("ringer").remove("filter").apply()
            }
        } catch (e: SecurityException) { /* no policy access: user must allow it in the Routines screen */ }
    }

    fun fire(c: Context, id: String, part: String) {
        val app = c.applicationContext
        val r = RoutineStore.load(app).firstOrNull { it.id == id } ?: return
        if (!r.enabled) return
        when (part) {
            "start" -> apply(app, r, true)
            "end" -> apply(app, r, false)
            "remind" -> {
                ChatNotifier.show(app, r.name, r.message.ifBlank { r.name }, onlyInBackground = false)
                if (r.id.startsWith("once_")) { RoutineStore.remove(app, r.id); return }     // one-time reminder from /remind
            }
        }
        rescheduleAll(app)
    }
}

class RoutineReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != RoutineScheduler.ACTION) return
        RoutineScheduler.fire(context, intent.getStringExtra("rid") ?: return, intent.getStringExtra("part") ?: return)
    }
}
