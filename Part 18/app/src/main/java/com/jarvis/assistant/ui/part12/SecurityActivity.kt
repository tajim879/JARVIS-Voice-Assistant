package com.jarvis.assistant.ui.part12

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.CompoundButton
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.ai.ActivityLog
import com.jarvis.assistant.background.JarvisConversationService
import com.jarvis.assistant.call.CallAssistantService
import com.jarvis.assistant.pc.PcBridgeService
import com.jarvis.assistant.util.ThemeManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Settings > Security & Backup: app lock, privacy mode, emergency stop, activity history, backup / restore. */
class SecurityActivity : AppCompatActivity() {

    private lateinit var col: LinearLayout
    private var includeKeys = false

    private val export = registerForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri: Uri? -> if (uri != null) doExport(uri) }
    private val import = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? -> if (uri != null) doImport(uri) }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Security & Backup")
        render()
    }

    private fun sw(text: String, on: Boolean, change: (Boolean) -> Unit): Switch = Switch(this).apply {
        this.text = text; isChecked = on; setTextColor(UiKit.primary(this@SecurityActivity)); textSize = 14f
        setOnCheckedChangeListener { _: CompoundButton, v: Boolean -> change(v) }
    }

    private fun render() {
        col.removeAllViews()
        val a = UiKit.card(this)
        a.addView(UiKit.label(this, "Lock and privacy", 15f, bold = true))
        a.addView(sw("Lock JARVIS with fingerprint / face / screen lock", AppLock.enabled(this)) { AppLock.setEnabled(this, it) })
        a.addView(sw("Privacy mode: hide message text in notifications", AppLock.privacyMode(this)) { AppLock.setPrivacyMode(this, it) })
        a.addView(UiKit.label(this, "API keys are stored encrypted with the Android Keystore.", 12f, muted = true))
        col.addView(a)

        val e = UiKit.card(this)
        e.addView(UiKit.label(this, "Emergency stop", 15f, bold = true))
        e.addView(UiKit.label(this, "Stops the voice session, the call assistant and the PC link at once. Open JARVIS again to start them.", 12f, muted = true))
        e.addView(UiKit.button(this, "STOP EVERYTHING") {
            try { startService(Intent(this, JarvisConversationService::class.java).setAction(JarvisConversationService.ACTION_STOP_ALL)) } catch (ex: Exception) { }
            CallAssistantService.stopWatch(this); PcBridgeService.stop(this)
            ActivityLog.add(this, "Emergency stop used")
            Toast.makeText(this, "Everything stopped", Toast.LENGTH_SHORT).show()
        })
        col.addView(e)

        val b = UiKit.card(this)
        b.addView(UiKit.label(this, "Backup and restore", 15f, bold = true))
        b.addView(UiKit.label(this, "Saves your settings, personas, routines, plugins, notes and call options to one file. Restore it on a new phone.", 12f, muted = true))
        b.addView(sw("Include API keys in the file (keep the file private)", includeKeys) { includeKeys = it })
        b.addView(UiKit.button(this, "Create backup file") { export.launch("jarvis-backup-" + SimpleDateFormat("yyyyMMdd-HHmm", Locale.US).format(Date()) + ".json") })
        b.addView(UiKit.button(this, "Restore from backup file") { import.launch(arrayOf("application/json", "*/*")) })
        col.addView(b)

        val h = UiKit.card(this)
        h.addView(UiKit.label(this, "Activity history", 15f, bold = true))
        val lines = ActivityLog.lines(this)
        if (lines.isEmpty()) h.addView(UiKit.label(this, "Nothing yet.", 12f, muted = true))
        val tf = SimpleDateFormat("dd MMM HH:mm", Locale.getDefault())
        for (l in lines.take(40)) h.addView(UiKit.label(this, tf.format(Date(l.substringBefore('|').toLongOrNull() ?: 0L)) + "  " + l.substringAfter('|'), 12f, muted = true))
        if (lines.isNotEmpty()) h.addView(UiKit.button(this, "Clear history") { ActivityLog.clear(this); render() })
        col.addView(h)
    }

    // ---- backup: every jarvis_* preference file (the encrypted key file is skipped unless the user asks) + plugin files
    private fun prefFiles(): List<String> {
        val dir = File(applicationInfo.dataDir, "shared_prefs")
        return (dir.listFiles() ?: emptyArray()).map { it.name.removeSuffix(".xml") }.filter { n ->
            (n.startsWith("jarvis_") || n == packageName + "_preferences") && !n.startsWith("jarvis_secure") && n != "jarvis_activity"
        }
    }

    private fun doExport(uri: Uri) {
        try {
            val root = JSONObject().put("app", "JARVIS").put("version", 1)
            val prefs = JSONObject()
            for (name in prefFiles()) {
                val o = JSONObject()
                for ((k, v) in getSharedPreferences(name, Context.MODE_PRIVATE).all) {
                    if (!includeKeys && (k.contains("api", true) && k.contains("key", true) || k.startsWith("key_"))) continue
                    val t = when (v) { is Boolean -> "b"; is Int -> "i"; is Long -> "l"; is Float -> "f"; else -> "s" }
                    o.put(k, JSONObject().put("t", t).put("v", v.toString()))
                }
                prefs.put(name, o)
            }
            root.put("prefs", prefs)
            if (includeKeys) {
                val keys = JSONObject()
                for (p in com.jarvis.assistant.ai.AiProvider.values()) keys.put(p.id, com.jarvis.assistant.ai.AiSettings.key(this, p))
                root.put("keys", keys)
            }
            val jva = JSONArray()
            File(filesDir, "jva").listFiles()?.forEach { jva.put(it.readText()) }
            root.put("plugins", jva)
            contentResolver.openOutputStream(uri)?.use { it.write(root.toString().toByteArray()) }
            ActivityLog.add(this, "Backup created")
            Toast.makeText(this, "Backup saved", Toast.LENGTH_LONG).show()
        } catch (e: Exception) { Toast.makeText(this, "Backup failed: " + e.message, Toast.LENGTH_LONG).show() }
    }

    private fun doImport(uri: Uri) {
        try {
            val root = JSONObject(contentResolver.openInputStream(uri)?.use { it.readBytes().toString(Charsets.UTF_8) } ?: return)
            if (root.optString("app") != "JARVIS") { Toast.makeText(this, "That is not a JARVIS backup", Toast.LENGTH_LONG).show(); return }
            AlertDialog.Builder(this).setTitle("Restore this backup?").setMessage("Your current settings will be replaced. The app should be reopened afterwards.")
                .setPositiveButton("Restore") { _, _ ->
                    val prefs = root.optJSONObject("prefs") ?: JSONObject()
                    for (name in prefs.keys()) {
                        val e = getSharedPreferences(name, Context.MODE_PRIVATE).edit()
                        val o = prefs.getJSONObject(name)
                        for (k in o.keys()) {
                            val x = o.getJSONObject(k); val v = x.optString("v")
                            when (x.optString("t")) { "b" -> e.putBoolean(k, v.toBoolean()); "i" -> e.putInt(k, v.toIntOrNull() ?: 0); "l" -> e.putLong(k, v.toLongOrNull() ?: 0L); "f" -> e.putFloat(k, v.toFloatOrNull() ?: 0f); else -> e.putString(k, v) }
                        }
                        e.commit()
                    }
                    root.optJSONObject("keys")?.let { ks -> for (p in com.jarvis.assistant.ai.AiProvider.values()) ks.optString(p.id).takeIf { it.isNotBlank() }?.let { com.jarvis.assistant.ai.AiSettings.setKey(this, p, it) } }
                    root.optJSONArray("plugins")?.let { a -> for (i in 0 until a.length()) com.jarvis.assistant.pro.JvaPlugins.install(this, a.getString(i)) }
                    ActivityLog.add(this, "Backup restored")
                    Toast.makeText(this, "Restored. Close and reopen JARVIS.", Toast.LENGTH_LONG).show()
                }.setNegativeButton("Cancel", null).show()
        } catch (e: Exception) { Toast.makeText(this, "Restore failed: " + e.message, Toast.LENGTH_LONG).show() }
    }
}
