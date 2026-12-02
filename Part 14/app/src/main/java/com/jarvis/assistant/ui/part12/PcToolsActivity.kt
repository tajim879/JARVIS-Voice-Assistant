package com.jarvis.assistant.ui.part12

import android.annotation.SuppressLint
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.util.Base64
import android.view.MotionEvent
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.pro.PhoneLink
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File

/** PC Tools: see the PC screen, share the clipboard, send / get files, type, press keys, use the phone as a touchpad, lock / sleep / volume. */
class PcToolsActivity : AppCompatActivity() {

    private lateinit var status: TextView
    private lateinit var shot: ImageView

    private val pickFile = registerForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? -> if (uri != null) upload(uri) }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        val col = UiKit.page(this, "PC Tools")
        status = UiKit.label(this, if (PhoneLink.isConfigured(this)) "Connected PC: " + PhoneLink.pcName(this) else "Pair a PC first (Settings > PC Control).", 12f, muted = true)
        col.addView(status)

        // ---- screen
        val s = UiKit.card(this)
        s.addView(UiKit.label(this, "PC screen", 15f, bold = true))
        shot = ImageView(this).apply { adjustViewBounds = true }
        s.addView(shot)
        s.addView(UiKit.button(this, "Show PC screen now") { screenshot() })
        col.addView(s)

        // ---- clipboard + typing
        val c = UiKit.card(this)
        c.addView(UiKit.label(this, "Clipboard and typing", 15f, bold = true))
        c.addView(UiKit.button(this, "PC clipboard \u2192 phone") { call("/clipboard/get", JSONObject()) { r ->
            val t = JSONObject(r).optString("text")
            (getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("pc", t))
            say("Copied from PC (" + t.length + " characters)")
        } })
        c.addView(UiKit.button(this, "Phone clipboard \u2192 PC") {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            val t = cm.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
            if (t.isBlank()) say("The phone clipboard is empty") else call("/clipboard/set", JSONObject().put("text", t)) { say("Sent to the PC clipboard") }
        })
        val typeBox = UiKit.input(this, "Text to type on the PC")
        c.addView(typeBox)
        c.addView(UiKit.button(this, "Type it on the PC") { call("/input/text", JSONObject().put("text", typeBox.text.toString())) { say("Typed") } })
        col.addView(c)

        // ---- keys
        val k = UiKit.card(this)
        k.addView(UiKit.label(this, "Keys", 15f, bold = true))
        var row = LinearLayout(this)
        val keys = listOf("Enter" to "enter", "Esc" to "esc", "Tab" to "tab", "Alt+Tab" to "alttab", "Copy" to "copy", "Paste" to "paste", "Undo" to "undo", "Close" to "close", "Up" to "up", "Down" to "down", "Left" to "left", "Right" to "right")
        keys.forEachIndexed { i, (label, key) ->
            row.addView(UiKit.chip(this, label, false) { call("/input/key", JSONObject().put("key", key)) {} })
            if (i % 4 == 3) { k.addView(row); row = LinearLayout(this) }
        }
        col.addView(k)

        // ---- touchpad
        val t = UiKit.card(this)
        t.addView(UiKit.label(this, "Touchpad: drag = move, tap = click, long-press = right click", 13f, bold = true))
        t.addView(touchpad())
        val sc = LinearLayout(this)
        sc.addView(UiKit.chip(this, "Scroll up", false) { call("/input/mouse", JSONObject().put("scroll", 3)) {} })
        sc.addView(UiKit.chip(this, "Scroll down", false) { call("/input/mouse", JSONObject().put("scroll", -3)) {} })
        sc.addView(UiKit.chip(this, "Double click", false) { call("/input/mouse", JSONObject().put("click", "double")) {} })
        t.addView(sc)
        col.addView(t)

        // ---- files
        val f = UiKit.card(this)
        f.addView(UiKit.label(this, "Files (PC workspace folder)", 15f, bold = true))
        f.addView(UiKit.button(this, "Send a file to the PC") { pickFile.launch("*/*") })
        f.addView(UiKit.button(this, "Get a file from the PC") { chooseDownload() })
        col.addView(f)

        // ---- power
        val p = UiKit.card(this)
        p.addView(UiKit.label(this, "Power and volume", 15f, bold = true))
        var pr = LinearLayout(this)
        val acts = listOf("Lock" to "lock", "Sleep" to "sleep", "Vol +" to "volup", "Vol -" to "voldown", "Mute" to "mute", "Shut down" to "shutdown", "Restart" to "restart", "Cancel shutdown" to "cancel")
        acts.forEachIndexed { i, (label, a) ->
            pr.addView(UiKit.chip(this, label, false) {
                if (a == "shutdown" || a == "restart" || a == "sleep") {
                    AlertDialog.Builder(this).setTitle("$label the PC?").setPositiveButton("Yes") { _, _ -> call("/power", JSONObject().put("action", a)) { r -> say(JSONObject(r).optString("message")) } }
                        .setNegativeButton("No", null).show()
                } else call("/power", JSONObject().put("action", a)) { r -> say(JSONObject(r).optString("message")) }
            })
            if (i % 3 == 2 || i == acts.size - 1) { p.addView(pr); pr = LinearLayout(this) }
        }
        col.addView(p)
    }

    private fun say(t: String) { status.text = t }

    private fun call(path: String, body: JSONObject, onOk: (String) -> Unit) {
        lifecycleScope.launch {
            val r = PhoneLink.call(this@PcToolsActivity, path, body, 40L)
            if (r.ok) onOk(r.text) else say(r.text)
        }
    }

    private fun screenshot() {
        say("Taking a screenshot ...")
        call("/screenshot", JSONObject().put("max_width", 1280)) { r ->
            val bytes = Base64.decode(JSONObject(r).optString("jpeg_base64"), Base64.DEFAULT)
            shot.setImageBitmap(BitmapFactory.decodeByteArray(bytes, 0, bytes.size))
            say("Screenshot " + bytes.size / 1024 + " KB")
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun touchpad(): View {
        val v = View(this)
        v.setBackgroundResource(com.jarvis.assistant.R.drawable.bg_jarvis_chip)
        v.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, UiKit.dp(this, 200))
        var lx = 0f; var ly = 0f; var downAt = 0L; var moved = false; var sent = 0L
        var accX = 0f; var accY = 0f
        v.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> { lx = e.x; ly = e.y; downAt = System.currentTimeMillis(); moved = false; accX = 0f; accY = 0f }
                MotionEvent.ACTION_MOVE -> {
                    accX += (e.x - lx) * 2.2f; accY += (e.y - ly) * 2.2f; lx = e.x; ly = e.y
                    if (kotlin.math.abs(accX) + kotlin.math.abs(accY) > 6) moved = true
                    val now = System.currentTimeMillis()
                    if (now - sent > 60 && (accX != 0f || accY != 0f)) {
                        sent = now
                        val dx = accX.toInt(); val dy = accY.toInt(); accX = 0f; accY = 0f
                        lifecycleScope.launch { PhoneLink.call(this@PcToolsActivity, "/input/mouse", JSONObject().put("dx", dx).put("dy", dy), 5L) }
                    }
                }
                MotionEvent.ACTION_UP -> if (!moved) {
                    val long = System.currentTimeMillis() - downAt > 500
                    lifecycleScope.launch { PhoneLink.call(this@PcToolsActivity, "/input/mouse", JSONObject().put("click", if (long) "right" else "left"), 5L) }
                }
            }
            true
        }
        return v
    }

    // ---- files
    private fun upload(uri: Uri) {
        say("Sending ...")
        lifecycleScope.launch {
            try {
                val name = (contentResolver.query(uri, null, null, null, null)?.use { c ->
                    val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME); if (c.moveToFirst() && i >= 0) c.getString(i) else null
                } ?: "file").replace(Regex("[^A-Za-z0-9._ -]"), "_")
                var total = 0L
                contentResolver.openInputStream(uri)?.use { input ->
                    val buf = ByteArray(500_000)
                    var first = true
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        total += n
                        if (total > 50_000_000L) { say("File is bigger than 50 MB"); return@launch }
                        val r = PhoneLink.call(this@PcToolsActivity, "/files/put_b64",
                            JSONObject().put("path", "from_phone/$name").put("b64", Base64.encodeToString(buf, 0, n, Base64.NO_WRAP)).put("append", !first), 60L)
                        if (!r.ok) { say(r.text); return@launch }
                        first = false
                    }
                }
                say("Sent $name (" + total / 1024 + " KB) to the PC folder from_phone")
            } catch (e: Exception) { say("Upload failed: " + e.message) }
        }
    }

    private fun chooseDownload() {
        val input = UiKit.input(this, "File path inside the workspace, e.g. notes.txt")
        AlertDialog.Builder(this).setTitle("Get a file from the PC").setView(input)
            .setPositiveButton("Download") { _, _ -> download(input.text.toString().trim()) }.setNegativeButton("Cancel", null).show()
    }

    private fun download(path: String) {
        if (path.isBlank()) return
        say("Downloading ...")
        lifecycleScope.launch {
            try {
                val dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: filesDir
                val out = File(dir, File(path).name)
                var offset = 0L
                out.outputStream().use { o ->
                    while (true) {
                        val r = PhoneLink.call(this@PcToolsActivity, "/files/get_b64", JSONObject().put("path", path).put("offset", offset).put("length", 500_000), 60L)
                        if (!r.ok) { say(r.text); return@launch }
                        val j = JSONObject(r.text)
                        val bytes = Base64.decode(j.optString("b64"), Base64.DEFAULT)
                        o.write(bytes); offset += bytes.size
                        if (j.optBoolean("eof") || bytes.isEmpty()) break
                    }
                }
                say("Saved to " + out.absolutePath)
            } catch (e: Exception) { say("Download failed: " + e.message) }
        }
    }
}
