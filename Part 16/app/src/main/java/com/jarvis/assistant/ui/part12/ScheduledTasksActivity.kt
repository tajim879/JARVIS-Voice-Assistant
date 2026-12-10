package com.jarvis.assistant.ui.part12

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.os.Bundle
import android.widget.LinearLayout
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.pro.ScheduleManager
import com.jarvis.assistant.pro.ScheduleStore
import com.jarvis.assistant.pro.ScheduledTaskLauncher
import com.jarvis.assistant.util.ThemeManager
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale

/** Settings / Home > Schedule: tell Jarvis WHAT to do and WHEN. Any task (call, message, music, open an app ...) or a plain reminder. */
class ScheduledTasksActivity : AppCompatActivity() {

    private lateinit var col: LinearLayout

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Schedule")
    }

    override fun onResume() { super.onResume(); render() }

    private fun render() {
        col.removeAllViews()
        col.addView(UiKit.label(this, "Choose what Jarvis should do and when. At that time JARVIS opens by itself and does it: " +
            "call someone, send a WhatsApp message, play a song, open an app, search the web ... You can also say it: \"kal shokal 8 tay Rahim ke call dao\".", 12f, muted = true))
        col.addView(UiKit.button(this, "+ Schedule a task") { edit() })
        val fmt = SimpleDateFormat("EEE, d MMM yyyy  HH:mm", Locale.getDefault())
        val items = ScheduleStore.load(this).sortedBy { it.atMillis }
        if (items.isEmpty()) col.addView(UiKit.label(this, "Nothing scheduled.", 13f, muted = true))
        for (it in items) {
            val c = UiKit.card(this)
            c.addView(UiKit.label(this, (if (it.type == "task") "\u25B6 " else "\u23F0 ") + it.text, 15f, bold = true))
            c.addView(UiKit.label(this, fmt.format(Date(it.atMillis)) + (if (it.repeat != "none") "  \u00B7  repeats " + it.repeat else "") + "  \u00B7  " + (if (it.type == "task") "Jarvis does it" else "reminder"), 12f, muted = true))
            val row = LinearLayout(this)
            if (it.type == "task") row.addView(UiKit.chip(this, "Run now", true) { ScheduledTaskLauncher.launch(this, it.text) })
            row.addView(UiKit.chip(this, "Delete", false) { ScheduleManager.cancel(this, it.id); ScheduleStore.remove(this, it.id); render() })
            c.addView(row)
            col.addView(c)
        }
    }

    private fun edit() {
        var kind = "task"; var repeat = "none"
        val cal = Calendar.getInstance().apply { add(Calendar.HOUR_OF_DAY, 1); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0) }
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(UiKit.dp(this@ScheduledTasksActivity, 20), UiKit.dp(this@ScheduledTasksActivity, 8), UiKit.dp(this@ScheduledTasksActivity, 20), 0) }
        val scroll = android.widget.ScrollView(this).apply { addView(box) }
        val what = UiKit.input(this, "What should Jarvis do? e.g. Call Rahim").apply { setSingleLine(false); minLines = 2 }
        val fmt = SimpleDateFormat("EEE d MMM yyyy, HH:mm", Locale.getDefault())
        fun redraw() {
            box.removeAllViews(); box.addView(what)
            val k = LinearLayout(this)
            k.addView(UiKit.chip(this, "Jarvis does it", kind == "task") { kind = "task"; redraw() })
            k.addView(UiKit.chip(this, "Reminder only", kind == "reminder") { kind = "reminder"; redraw() })
            box.addView(k)
            box.addView(UiKit.button(this, "Date and time: " + fmt.format(cal.time)) {
                DatePickerDialog(this, { _, y, m, d ->
                    cal.set(y, m, d)
                    TimePickerDialog(this, { _, h, mi -> cal.set(Calendar.HOUR_OF_DAY, h); cal.set(Calendar.MINUTE, mi); redraw() }, cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE), true).show()
                }, cal.get(Calendar.YEAR), cal.get(Calendar.MONTH), cal.get(Calendar.DAY_OF_MONTH)).show()
            })
            val r = LinearLayout(this)
            for ((v, t) in listOf("none" to "Once", "daily" to "Every day", "weekly" to "Every week")) r.addView(UiKit.chip(this, t, repeat == v) { repeat = v; redraw() })
            box.addView(r)
        }
        redraw()
        AlertDialog.Builder(this).setTitle("New scheduled task").setView(scroll)
            .setPositiveButton("Schedule") { _, _ ->
                val text = what.text.toString().trim()
                if (text.isEmpty()) return@setPositiveButton
                if (cal.timeInMillis <= System.currentTimeMillis()) cal.add(Calendar.DAY_OF_YEAR, 1)
                ScheduleManager.create(this, kind, text, cal.timeInMillis, repeat)
                com.jarvis.assistant.ai.ActivityLog.add(this, "Scheduled: " + text.take(60))
                render()
            }.setNegativeButton("Cancel", null).show()
    }
}
