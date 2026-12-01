package com.jarvis.assistant.ui.part12

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.provider.ContactsContract
import android.widget.CompoundButton
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.call.CallAssistantService
import com.jarvis.assistant.call.CallAssistantStore
import com.jarvis.assistant.util.ThemeManager
import java.text.DateFormat
import java.util.Date

/**
 * Settings > Call Assistant. Three things:
 *  1. the QUESTION the persona asks the caller,
 *  2. FAVORITE numbers (picked from contacts) that always ring you directly,
 *  3. "Now I am ..." options (sleep, eat, play ... add your own). One selected = Jarvis answers other callers and tells them
 *     what you are doing, in the caller's language. Tap the selected one again to unselect it; with none selected calls ring you.
 */
class CallAssistantActivity : AppCompatActivity() {

    private lateinit var col: LinearLayout

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { render() }
    private val pickContact = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        val uri = r.data?.data
        if (r.resultCode == Activity.RESULT_OK && uri != null) {
            contentResolver.query(uri, arrayOf(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME, ContactsContract.CommonDataKinds.Phone.NUMBER), null, null, null)?.use {
                if (it.moveToFirst()) CallAssistantStore.addFavorite(this, it.getString(0) ?: "", it.getString(1) ?: "")
            }
            render()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Call Assistant")
        render()
    }

    private fun render() {
        col.removeAllViews()
        col.addView(UiKit.label(this,
            "When someone calls and an option below is selected, Jarvis (in your current persona) answers, asks your question, listens, " +
                "then tells the caller what you are doing in the caller's language and sends you the reason as a notification.", 12f, muted = true))

        // ---- on/off + permissions
        val top = UiKit.card(this)
        val sw = Switch(this).apply {
            text = "Answer calls for me"; isChecked = CallAssistantStore.isEnabled(this@CallAssistantActivity)
            setTextColor(UiKit.primary(this@CallAssistantActivity))
            setOnCheckedChangeListener { _: CompoundButton, on: Boolean ->
                CallAssistantStore.setEnabled(this@CallAssistantActivity, on)
                if (on && !CallAssistantService.hasCallPermissions(this@CallAssistantActivity)) askPermissions()
                com.jarvis.assistant.call.StatusSync.onChanged(this@CallAssistantActivity)
            }
        }
        top.addView(sw)
        if (!CallAssistantService.hasCallPermissions(this)) {
            top.addView(UiKit.label(this, "Permissions are missing (phone state, call log, answer calls, microphone).", 12f, muted = true))
            top.addView(UiKit.button(this, "Allow permissions") { askPermissions() })
        } else {
            top.addView(UiKit.label(this, "Permissions OK. Tip: turn off battery optimization for JARVIS so it can wake for calls.", 12f, muted = true))
        }
        col.addView(top)

        // ---- 1. question
        val q = UiKit.card(this)
        q.addView(UiKit.label(this, "1. Question for the caller", 15f, bold = true))
        val qi: EditText = UiKit.input(this, "e.g. Who are you and why are you calling?", CallAssistantStore.question(this)).apply { setSingleLine(false); minLines = 2 }
        q.addView(qi)
        q.addView(UiKit.button(this, "Save question") { CallAssistantStore.setQuestion(this, qi.text?.toString().orEmpty()); Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show() })
        col.addView(q)

        // ---- 2. favorites
        val f = UiKit.card(this)
        f.addView(UiKit.label(this, "2. Favorite numbers (ring directly, no question)", 15f, bold = true))
        val favs = CallAssistantStore.favorites(this)
        if (favs.isEmpty()) f.addView(UiKit.label(this, "None yet.", 12f, muted = true))
        for (fav in favs) {
            f.addView(UiKit.chip(this, fav.name + "  " + fav.number + "   \u2715", false) { CallAssistantStore.removeFavorite(this, fav.number); render() })
        }
        f.addView(UiKit.button(this, "Add from contacts") {
            pickContact.launch(Intent(Intent.ACTION_PICK, ContactsContract.CommonDataKinds.Phone.CONTENT_URI))
        })
        f.addView(UiKit.button(this, "Add a number by hand") {
            val input = UiKit.input(this, "+8801...")
            input.inputType = android.text.InputType.TYPE_CLASS_PHONE
            AlertDialog.Builder(this).setTitle("Favorite number").setView(input)
                .setPositiveButton("Add") { _, _ -> CallAssistantStore.addFavorite(this, "", input.text.toString()); render() }
                .setNegativeButton("Cancel", null).show()
        })
        col.addView(f)

        // ---- 3. now I am
        val s = UiKit.card(this)
        s.addView(UiKit.label(this, "3. Now I am ...", 15f, bold = true))
        val sel = CallAssistantStore.selected(this)
        s.addView(UiKit.label(this, if (sel == null) "Nothing selected: every call rings you." else "Selected: $sel. Tap it again to unselect. Long-press an option to delete it.", 12f, muted = true))
        var row = LinearLayout(this)
        val all = CallAssistantStore.statuses(this)
        all.forEachIndexed { i, name ->
            val chip = UiKit.chip(this, name, name == sel) { CallAssistantStore.toggle(this, name); render() }
            chip.setOnLongClickListener {
                AlertDialog.Builder(this).setTitle("Delete \"$name\"?").setPositiveButton("Delete") { _, _ -> CallAssistantStore.removeStatus(this, name); render() }
                    .setNegativeButton("Cancel", null).show(); true
            }
            row.addView(chip)
            if (i % 2 == 1 || i == all.size - 1) { s.addView(row); row = LinearLayout(this) }
        }
        s.addView(UiKit.button(this, "+ Add an option") {
            val input = UiKit.input(this, "e.g. Reading")
            AlertDialog.Builder(this).setTitle("New option").setView(input)
                .setPositiveButton("Add") { _, _ -> CallAssistantStore.addStatus(this, input.text.toString()); render() }
                .setNegativeButton("Cancel", null).show()
        })
        s.addView(UiKit.label(this, "Add the \"Now I am\" widget to your home screen to change this in one tap.", 12f, muted = true))
        col.addView(s)

        // ---- test + log
        val t = UiKit.card(this)
        t.addView(UiKit.label(this, "Test", 15f, bold = true))
        t.addView(UiKit.label(this, "Runs the whole flow without a real call: Jarvis asks your question, then you answer as the caller.", 12f, muted = true))
        t.addView(UiKit.button(this, "Test the call flow") {
            if (CallAssistantStore.selected(this) == null) Toast.makeText(this, "Select a \"Now I am\" option first", Toast.LENGTH_LONG).show()
            else CallAssistantService.start(this, "", true)
        })
        col.addView(t)

        val l = UiKit.card(this)
        l.addView(UiKit.label(this, "Recent calls", 15f, bold = true))
        val log = CallAssistantStore.log(this)
        if (log.isEmpty()) l.addView(UiKit.label(this, "No calls handled yet.", 12f, muted = true))
        val fmt = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT)
        for (e in log.take(15)) {
            l.addView(UiKit.label(this, e.number + "  \u00B7  " + fmt.format(Date(e.time)), 13f, bold = true))
            l.addView(UiKit.label(this, "You were: " + e.status + (if (e.language.isNotBlank()) "  \u00B7  " + e.language else "") + "\n" + e.reason, 12f, muted = true))
        }
        col.addView(l)
    }

    private fun askPermissions() {
        val list = arrayListOf(Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_CALL_LOG, Manifest.permission.ANSWER_PHONE_CALLS,
            Manifest.permission.RECORD_AUDIO, Manifest.permission.READ_CONTACTS)
        permissions.launch(list.toTypedArray())
    }
}
