package com.jarvis.assistant.ui.part12

import android.app.AlarmManager
import android.app.TimePickerDialog
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.routine.Routine
import com.jarvis.assistant.routine.RoutineScheduler
import com.jarvis.assistant.routine.RoutineStore
import com.jarvis.assistant.util.ThemeManager

/** Settings > Routines: silent times (school, office, sleep ...) and reminders (breakfast, water, medicine ...). */
class RoutinesActivity : AppCompatActivity() {

    private lateinit var col: LinearLayout

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Routines")
    }

    override fun onResume() {
        super.onResume()
        RoutineScheduler.rescheduleAll(this)
        render()
    }

    private fun render() {
        col.removeAllViews()
        col.addView(UiKit.label(this, "Silent times switch the phone to silent / vibrate / do-not-disturb on the days and hours you choose. " +
            "Reminders notify you (and your PC) at fixed times or every few hours.", 12f, muted = true))

        // permissions
        if (!RoutineScheduler.hasPolicyAccess(this) || (Build.VERSION.SDK_INT >= 31 && !(getSystemService(Context.ALARM_SERVICE) as AlarmManager).canScheduleExactAlarms())) {
            val perm = UiKit.card(this)
            perm.addView(UiKit.label(this, "Allow these so the times are exact", 14f, bold = true))
            if (!RoutineScheduler.hasPolicyAccess(this)) {
                perm.addView(UiKit.label(this, "Do-not-disturb access is needed for full Silent mode (without it the phone only vibrates).", 12f, muted = true))
                perm.addView(UiKit.button(this, "Allow do-not-disturb access") { startActivity(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS)) })
            }
            if (Build.VERSION.SDK_INT >= 31 && !(getSystemService(Context.ALARM_SERVICE) as AlarmManager).canScheduleExactAlarms()) {
                perm.addView(UiKit.button(this, "Allow exact alarms") { startActivity(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM)) })
            }
            col.addView(perm)
        }

        val list = RoutineStore.load(this)
        section("Silent times", list.filter { it.kind == "silent" }, "silent")
        section("Reminders", list.filter { it.kind == "reminder" }, "reminder")
    }

    private fun section(title: String, items: List<Routine>, kind: String) {
        val card = UiKit.card(this)
        card.addView(UiKit.label(this, title, 16f, bold = true))
        if (items.isEmpty()) card.addView(UiKit.label(this, "None yet.", 12f, muted = true))
        for (r in items) {
            val row = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
            val sw = Switch(this).apply {
                text = r.name; isChecked = r.enabled; setTextColor(UiKit.primary(this@RoutinesActivity))
                setOnCheckedChangeListener { _, on -> RoutineStore.put(this@RoutinesActivity, r.copy(enabled = on)) }
            }
            row.addView(sw)
            val detail = if (kind == "silent")
                RoutineStore.fmt(r.start) + " - " + RoutineStore.fmt(r.end) + "  \u00B7  " + RoutineStore.daysText(r.days) + "  \u00B7  " + r.mode
            else RoutineStore.fmt(r.start) + (if (r.everyMin > 0) " every " + (if (r.everyMin % 60 == 0) (r.everyMin / 60).toString() + "h" else r.everyMin.toString() + "min") + " until " + RoutineStore.fmt(r.end) else "") +
                "  \u00B7  " + RoutineStore.daysText(r.days) + "\n" + r.message
            row.addView(UiKit.label(this, detail, 12f, muted = true))
            val actions = LinearLayout(this)
            actions.addView(UiKit.chip(this, "Edit", false) { edit(r) })
            actions.addView(UiKit.chip(this, "Delete", false) { RoutineStore.remove(this, r.id); render() })
            row.addView(actions)
            card.addView(row)
        }
        card.addView(UiKit.button(this, if (kind == "silent") "+ Add silent time" else "+ Add reminder") {
            edit(Routine(RoutineStore.newId(), kind, "", RoutineStore.ALL_DAYS, 8 * 60, if (kind == "silent") 9 * 60 else 22 * 60, "silent", "", 0, true), true)
        })
        card.addView(UiKit.label(this, "Quick add:", 12f, muted = true))
        var line = LinearLayout(this)
        val presets = RoutineStore.presets().filter { it.kind == kind }
        presets.forEachIndexed { i, p ->
            line.addView(UiKit.chip(this, p.name, false) { RoutineStore.put(this, p.copy(id = RoutineStore.newId())); render() })
            if (i % 3 == 2 || i == presets.size - 1) { card.addView(line); line = LinearLayout(this) }
        }
        col.addView(card)
    }

    private fun edit(original: Routine, isNew: Boolean = false) {
        var r = original
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(UiKit.dp(this@RoutinesActivity, 20), UiKit.dp(this@RoutinesActivity, 8), UiKit.dp(this@RoutinesActivity, 20), 0) }
        val scroll = android.widget.ScrollView(this).apply { addView(box) }
        val name: EditText = UiKit.input(this, "Name (e.g. School)", r.name)
        box.addView(name)
        var msg: EditText? = null
        if (r.kind == "reminder") { msg = UiKit.input(this, "Message", r.message); box.addView(msg) }

        fun redrawInside() {
            box.removeAllViews(); box.addView(name); msg?.let { box.addView(it) }
            box.addView(UiKit.label(this, "Days", 12f, muted = true))
            val dRow = LinearLayout(this)
            for (d in listOf(1, 2, 3, 4, 5, 6, 7)) {
                dRow.addView(UiKit.chip(this, RoutineStore.DAY_NAMES[d]!!.take(2), d in r.days) {
                    r = r.copy(days = if (d in r.days) r.days - d else r.days + d); redrawInside()
                })
            }
            box.addView(dRow)
            box.addView(UiKit.button(this, (if (r.kind == "silent") "Start " else "At ") + RoutineStore.fmt(r.start)) {
                TimePickerDialog(this, { _, h, m -> r = r.copy(start = h * 60 + m); redrawInside() }, r.start / 60, r.start % 60, true).show()
            })
            if (r.kind == "silent") {
                box.addView(UiKit.button(this, "End " + RoutineStore.fmt(r.end)) {
                    TimePickerDialog(this, { _, h, m -> r = r.copy(end = h * 60 + m); redrawInside() }, r.end / 60, r.end % 60, true).show()
                })
                box.addView(UiKit.label(this, "Mode", 12f, muted = true))
                val mRow = LinearLayout(this)
                for ((k, v) in listOf("silent" to "Silent", "vibrate" to "Vibrate", "dnd" to "Do not disturb")) mRow.addView(UiKit.chip(this, v, r.mode == k) { r = r.copy(mode = k); redrawInside() })
                box.addView(mRow)
            } else {
                box.addView(UiKit.label(this, "Repeat", 12f, muted = true))
                val rRow = LinearLayout(this)
                for ((m, t) in listOf(0 to "Once", 30 to "30 min", 60 to "1 h", 120 to "2 h", 180 to "3 h")) rRow.addView(UiKit.chip(this, t, r.everyMin == m) { r = r.copy(everyMin = m); redrawInside() })
                box.addView(rRow)
                if (r.everyMin > 0) box.addView(UiKit.button(this, "Until " + RoutineStore.fmt(r.end)) {
                    TimePickerDialog(this, { _, h, m -> r = r.copy(end = h * 60 + m); redrawInside() }, r.end / 60, r.end % 60, true).show()
                })
            }
        }
        redrawInside()
        AlertDialog.Builder(this).setTitle(if (isNew) "New" else "Edit").setView(scroll)
            .setPositiveButton("Save") { _, _ ->
                val n = name.text.toString().trim().ifBlank { if (r.kind == "silent") "Silent time" else "Reminder" }
                RoutineStore.put(this, r.copy(name = n, message = msg?.text?.toString()?.trim().orEmpty().ifBlank { n }))
                render()
            }
            .setNegativeButton("Cancel", null).show()
    }
}
