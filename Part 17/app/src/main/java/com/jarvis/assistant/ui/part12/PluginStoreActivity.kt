package com.jarvis.assistant.ui.part12

import android.content.Context
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.pro.JvaPlugins
import com.jarvis.assistant.pro.PluginImporter
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** Plugin Store: lists every plugin file of a GitHub folder (default: the project's plugin-store folder) and installs it in one tap. */
class PluginStoreActivity : AppCompatActivity() {

    private class Item(val file: String, val jva: String, val id: String, val name: String, val category: String, val description: String, val note: String, val version: String)

    private val http = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS).build()
    private lateinit var col: LinearLayout
    private lateinit var status: TextView
    private val items = ArrayList<Item>()
    private var filter = "all"

    private fun prefs() = getSharedPreferences("jarvis_plugin_store", Context.MODE_PRIVATE)
    private fun source(): String = prefs().getString("source", "tajim879/JARVIS-Voice-Assistant/plugin-store") ?: "tajim879/JARVIS-Voice-Assistant/plugin-store"

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Plugin Store")
        status = UiKit.label(this, "", 12f, muted = true)
        load()
    }

    private fun load() {
        col.removeAllViews()
        col.addView(UiKit.label(this, "Source: " + source() + "  (GitHub folder: owner/repo/path)", 11f, muted = true))
        val bar = LinearLayout(this)
        bar.addView(UiKit.chip(this, "Refresh", false) { load() })
        bar.addView(UiKit.chip(this, "Change source", false) { changeSource() })
        col.addView(bar)
        col.addView(status)
        status.text = "Loading the store ..."
        lifecycleScope.launch {
            val err = withContext(Dispatchers.IO) { fetchAll() }
            status.text = err ?: ""
            render()
        }
    }

    private fun changeSource() {
        val input = UiKit.input(this, "owner/repo/path", source())
        AlertDialog.Builder(this).setTitle("Plugin store source").setView(input)
            .setPositiveButton("Save") { _, _ -> prefs().edit().putString("source", input.text.toString().trim().trim('/')).apply(); load() }
            .setNeutralButton("Reset") { _, _ -> prefs().edit().remove("source").apply(); load() }
            .setNegativeButton("Cancel", null).show()
    }

    private fun get(url: String): String? = try {
        http.newCall(Request.Builder().url(url).header("Accept", "application/vnd.github+json").build()).execute().use { r ->
            if (r.isSuccessful) r.body?.string() else null
        }
    } catch (e: Exception) { null }

    /** Returns an error text or null. */
    private fun fetchAll(): String? {
        items.clear()
        val parts = source().split("/")
        if (parts.size < 3) return "Source must look like owner/repo/path"
        val api = "https://api.github.com/repos/" + parts[0] + "/" + parts[1] + "/contents/" + parts.drop(2).joinToString("/") { java.net.URLEncoder.encode(it, "UTF-8").replace("+", "%20") }
        val raw = get(api) ?: return "Could not reach GitHub (internet, or the folder does not exist yet: push the plugin-store folder to the repository)."
        val arr = try { JSONArray(raw) } catch (e: Exception) { return "The source is not a folder." }
        for (i in 0 until arr.length()) {
            if (items.size >= 40) break
            val f = arr.getJSONObject(i)
            val name = f.optString("name")
            if (f.optString("type") != "file" || name.startsWith("README", true) || f.optLong("size") > 1_500_000) continue
            val text = get(f.optString("download_url")) ?: continue
            val conv = PluginImporter.convert(name, text)
            val jva = conv.jva ?: continue
            try {
                val o = JSONObject(jva)
                items.add(Item(name, jva, o.optString("id"), o.optString("name"), o.optString("category", "tools"), o.optString("description"), conv.message, o.optString("version")))
            } catch (e: Exception) { }
        }
        return if (items.isEmpty()) "The store is empty." else null
    }

    private fun render() {
        // keep the top rows (source, buttons, status): remove only previous cards
        for (i in col.childCount - 1 downTo 0) if (col.getChildAt(i).tag == "item" || col.getChildAt(i).tag == "filter") col.removeViewAt(i)
        val installed = JvaPlugins.list(this).map { it.id }.toSet()
        val bar = LinearLayout(this).apply { tag = "filter" }
        for (c in listOf("all", "games", "coding", "tools")) bar.addView(UiKit.chip(this, c, filter == c) { filter = c; render() })
        col.addView(bar)
        for (it in items.filter { filter == "all" || it.category == filter }) {
            val card = UiKit.card(this); card.tag = "item"
            card.addView(UiKit.label(this, it.name + "  \u00B7  " + it.category, 16f, bold = true))
            if (it.description.isNotBlank()) card.addView(UiKit.label(this, it.description, 12f, muted = true))
            val has = it.id in installed
            val newer = has && it.version.isNotBlank() && JvaPlugins.installedVersion(this, it.id) != it.version
            val row = LinearLayout(this)
            if (!has || newer) row.addView(UiKit.chip(this, if (newer) "Update to v" + it.version else "Install", true) {
                val perms = JvaPlugins.permissionsOf(it.jva)
                androidx.appcompat.app.AlertDialog.Builder(this).setTitle(it.name + " will:")
                    .setMessage("- " + perms.joinToString("\n- ") + "\n\nOnly install plugins you trust.")
                    .setPositiveButton("Install") { _, _ ->
                        val err = JvaPlugins.install(this, it.jva)
                        com.jarvis.assistant.ai.ActivityLog.add(this, "Plugin installed: " + it.name)
                        android.widget.Toast.makeText(this, err ?: (it.name + " installed"), android.widget.Toast.LENGTH_SHORT).show()
                        render()
                    }.setNegativeButton("Cancel", null).show()
            })
            if (has) row.addView(UiKit.chip(this, if (newer) "Installed (older)" else "Installed \u2713", false) {})
            card.addView(row)
            col.addView(card)
        }
    }
}
