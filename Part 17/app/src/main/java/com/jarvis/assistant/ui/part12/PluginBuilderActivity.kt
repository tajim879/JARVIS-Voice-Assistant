package com.jarvis.assistant.ui.part12

import android.os.Bundle
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.ai.AiClient
import com.jarvis.assistant.ai.AiMessage
import com.jarvis.assistant.pro.JvaPlugins
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.launch
import org.json.JSONObject

/** Custom Plugin Builder: describe a plugin and the AI writes it (a game / app / tool / coding mode), or write the instructions yourself. */
class PluginBuilderActivity : AppCompatActivity() {

    private lateinit var status: TextView
    private lateinit var col: LinearLayout
    private var category = "games"

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Plugin Builder")
        col.addView(UiKit.label(this, "Describe what you want. Examples: \"a flappy-bird style game with gravity\", \"a mortgage calculator\", \"a mode that reviews my Python code like a senior engineer\".", 12f, muted = true))
        val card = UiKit.card(this)
        val name: EditText = UiKit.input(this, "Plugin name")
        val desc: EditText = UiKit.input(this, "What should it do?").apply { setSingleLine(false); minLines = 4 }
        card.addView(name); card.addView(desc)
        val row = LinearLayout(this)
        fun chips() { row.removeAllViews(); for (c in listOf("games", "coding", "tools")) row.addView(UiKit.chip(this, c, c == category) { category = c; chips() }) }
        chips(); card.addView(row)
        status = UiKit.label(this, "", 12f, muted = true)
        card.addView(UiKit.button(this, "Build with AI") { build(name.text.toString().trim(), desc.text.toString().trim()) })
        card.addView(UiKit.button(this, "Save as instructions only (no AI)") {
            if (name.text.isBlank() || desc.text.isBlank()) { status.text = "Give a name and the instructions."; return@button }
            val o = JSONObject().put("jva", 1).put("id", name.text.toString().lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_').take(36).ifEmpty { "my_plugin" })
                .put("name", name.text.toString().trim()).put("category", category).put("description", "My plugin").put("version", "1").put("instructions", desc.text.toString().trim())
            install(o.toString())
        })
        card.addView(status)
        col.addView(card)
    }

    private fun build(name: String, desc: String) {
        if (desc.isBlank()) { status.text = "Describe the plugin first."; return }
        status.text = "The AI is writing your plugin (about a minute) ..."
        lifecycleScope.launch {
            val system = """
You create plugins for the JARVIS assistant. Return ONLY one JSON object, no markdown fence, no commentary:
{"jva":1,"id":"lowercase_id","name":"...","category":"$category","description":"one line","version":"1","instructions":"text that is added to the assistant's brain while the plugin is installed (may be empty for pure games)","html":"<complete single-file HTML ...>"}
Rules for the "html" field (use it for games and apps; omit it for coding or instruction plugins): ONE self-contained file, no external scripts, fonts, images or network calls (it runs offline in a WebView),
mobile first: meta viewport, touch and pointer events, canvas sized to the screen, dark modern UI (background #0f1115, accent #4da3ff), real physics where a game needs it (velocity, friction, elastic collisions), a restart button and a score. It must work without any console errors.
""".trimIndent()
            val r = AiClient.chat(this@PluginBuilderActivity, system, listOf(AiMessage("user", (if (name.isNotBlank()) "Name: $name\n" else "") + "Category: $category\nWhat it should do: $desc")))
            if (!r.ok) { status.text = "Failed: " + r.error; return@launch }
            val text = r.text!!.trim().removePrefix("```json").removePrefix("```").removeSuffix("```").trim()
            val start = text.indexOf('{'); val end = text.lastIndexOf('}')
            if (start < 0 || end <= start) { status.text = "The AI did not return a plugin. Try again with a shorter description."; return@launch }
            install(text.substring(start, end + 1))
        }
    }

    private fun install(jva: String) {
        val perms = JvaPlugins.permissionsOf(jva)
        androidx.appcompat.app.AlertDialog.Builder(this).setTitle("Install this plugin?")
            .setMessage("It will:\n- " + perms.joinToString("\n- ") + "\n\nOnly continue if you trust it.")
            .setPositiveButton("Install") { _, _ ->
                val err = JvaPlugins.install(this, jva)
                status.text = err ?: "Installed. Open Settings > Plugins to use it."
            }.setNegativeButton("Cancel", null).show()
    }
}
