package com.jarvis.assistant.ui.part12

import android.net.Uri
import android.os.Bundle
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.pro.JvaPlugins
import com.jarvis.assistant.pro.PhoneLink
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.launch
import org.json.JSONObject
import android.widget.LinearLayout

/** Settings > Plugins: only .jva files. Games, high-level coding modes and tools plug in automatically. */
class PluginsActivity : AppCompatActivity() {

    private lateinit var col: LinearLayout
    private lateinit var status: TextView

    private val pick = registerForActivityResult(ActivityResultContracts.GetMultipleContents()) { uris: List<Uri> ->
        var ok = 0
        val errors = ArrayList<String>()
        for (u in uris) {
            val name = (u.lastPathSegment.orEmpty()).substringAfterLast('/')
            val text = try { contentResolver.openInputStream(u)?.use { it.readBytes().take(2_000_000).toByteArray().toString(Charsets.UTF_8) } } catch (e: Exception) { null }
            if (text == null) { errors.add("$name: cannot read"); continue }
            val conv = com.jarvis.assistant.pro.PluginImporter.convert(name, text)
            if (conv.jva == null) { errors.add("$name: " + conv.message); continue }
            val err = JvaPlugins.install(this, conv.jva)
            if (err == null) { ok++; if (conv.message != "jva") errors.add("$name: plugged in as " + conv.message) } else errors.add("$name: $err")
        }
        status.text = "$ok plugin(s) plugged in." + if (errors.isNotEmpty()) "\n" + errors.joinToString("\n") else ""
        render()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Plugins")
        status = UiKit.label(this, "", 12f, muted = true)
        render()
    }

    private fun render() {
        col.removeAllViews()
        col.addView(UiKit.label(this,
            "Any plugin works: .jva, JARVIS tool JSON, OpenAPI JSON, ChatGPT ai-plugin.json, tool lists, .html games, .py scripts, .md/.txt instructions. " +
                "It is converted to .jva and plugged in automatically.", 12f, muted = true))
        col.addView(UiKit.button(this, "Plugin Store (one-tap install)") { startActivity(android.content.Intent(this, PluginStoreActivity::class.java)) })
        col.addView(UiKit.button(this, "Build a plugin with AI") { startActivity(android.content.Intent(this, PluginBuilderActivity::class.java)) })
        col.addView(UiKit.button(this, "Import plugin file(s)") { pick.launch("*/*") })
        col.addView(UiKit.button(this, "Sync with PC (both ways)") {
            status.text = "Syncing ..."
            lifecycleScope.launch { status.text = try { JvaPlugins.syncWithPc(this@PluginsActivity) } catch (e: Exception) { "Sync failed: " + e.message }; render() }
        })
        col.addView(status)
        val items = JvaPlugins.list(this)
        if (items.isEmpty()) col.addView(UiKit.label(this, "No plugins yet.", 13f, muted = true))
        for (p in items) {
            val card = UiKit.card(this)
            card.addView(UiKit.label(this, p.name + "  ·  " + p.category, 16f, bold = true))
            if (p.description.isNotBlank()) card.addView(UiKit.label(this, p.description, 12f, muted = true))
            val parts = ArrayList<String>()
            if (p.instructions.isNotBlank()) parts.add("adds instructions")
            if (p.toolNames.isNotEmpty()) parts.add(p.toolNames.size.toString() + " voice tool(s)")
            if (p.hasHtml) parts.add("playable")
            if (p.hasPython) parts.add("PC script")
            card.addView(UiKit.label(this, parts.joinToString(" · "), 11f, muted = true))
            val row = LinearLayout(this)
            if (p.hasHtml) row.addView(UiKit.chip(this, "Play", true) {
                startActivity(android.content.Intent(this, JvaRunActivity::class.java).putExtra(JvaRunActivity.EXTRA_ID, p.id))
            })
            if (p.hasPython) row.addView(UiKit.chip(this, "Run on PC", false) { runOnPc(p.id) })
            row.addView(UiKit.chip(this, "Remove", false) { JvaPlugins.remove(this, p.id); render() })
            card.addView(row)
            col.addView(card)
        }
    }

    private fun runOnPc(id: String) {
        androidx.appcompat.app.AlertDialog.Builder(this)
            .setTitle("Run this plugin on your PC?")
            .setMessage("It will start a script on the paired PC. Only continue if you trust this plugin.")
            .setPositiveButton("Allow") { _, _ ->
                lifecycleScope.launch {
                    val r = PhoneLink.call(this@PluginsActivity, "/plugins/run", JSONObject().put("id", id), 30L)
                    Toast.makeText(this@PluginsActivity, if (r.ok) "Started on the PC" else r.text, Toast.LENGTH_LONG).show()
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }
}
