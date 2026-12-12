package com.jarvis.assistant.ui.part12

import android.os.Bundle
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.ai.AiClient
import com.jarvis.assistant.ai.AiProvider
import com.jarvis.assistant.ai.AiSettings
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.launch

/** Settings > AI Providers: ChatGPT, Gemini, Claude, OpenRouter or any OpenAI-compatible server. */
class AiProvidersActivity : AppCompatActivity() {

    private lateinit var selected: AiProvider
    private lateinit var chips: LinearLayout
    private lateinit var form: LinearLayout
    private lateinit var result: TextView
    private var keyInput: EditText? = null
    private var modelInput: EditText? = null
    private var imageModelInput: EditText? = null
    private var urlInput: EditText? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        selected = AiSettings.active(this)
        val col = UiKit.page(this, "AI Providers")
        col.addView(UiKit.label(this,
            "Pick the AI that answers chat, math, web research and PC questions. Use your own API key. " +
                "The live voice conversation still runs on Gemini Live, so keep a Gemini key too if you want to talk to Jarvis.",
            12f, muted = true))
        val top = UiKit.card(this)
        top.addView(UiKit.label(this, "Active provider", 13f, muted = true))
        chips = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        top.addView(chips)
        col.addView(top)
        form = UiKit.card(this)
        col.addView(form)
        result = UiKit.label(this, "", 12f, muted = true)
        col.addView(result)
        render()
    }

    private fun render() {
        val active = AiSettings.active(this)
        chips.removeAllViews()
        var row = LinearLayout(this)
        AiProvider.values().forEachIndexed { i, p ->
            val label = p.label.substringBefore(" (") + if (p == active) "  ✓" else ""
            row.addView(UiKit.chip(this, label, p == selected) { selected = p; render() })
            if (i % 2 == 1) { chips.addView(row); row = LinearLayout(this) }
        }
        if (row.childCount > 0) chips.addView(row)

        form.removeAllViews()
        form.addView(UiKit.label(this, selected.label, 16f, bold = true))
        form.addView(UiKit.label(this, "API key", 12f, muted = true))
        keyInput = UiKit.input(this, selected.keyHint, AiSettings.key(this, selected), secret = true)
        form.addView(keyInput)
        form.addView(UiKit.label(this, "Model (any model your key can use)", 12f, muted = true))
        modelInput = UiKit.input(this, selected.defaultModel.ifEmpty { "model name" }, AiSettings.model(this, selected))
        form.addView(modelInput)
        if (selected != AiProvider.ANTHROPIC) {
            form.addView(UiKit.label(this, "Image model for drawing and editing pictures (optional)", 12f, muted = true))
            imageModelInput = UiKit.input(this, "e.g. " + AiSettings.imageModel(this, selected).ifEmpty { "an image-capable model" }, AiSettings.imageModel(this, selected))
            form.addView(imageModelInput)
        } else imageModelInput = null
        if (selected == AiProvider.CUSTOM || selected == AiProvider.OPENROUTER || selected == AiProvider.OPENAI) {
            form.addView(UiKit.label(this, "Server URL (leave as is unless you use your own server)", 12f, muted = true))
            urlInput = UiKit.input(this, "https://host/v1/", AiSettings.baseUrl(this, selected))
            form.addView(urlInput)
        } else urlInput = null
        form.addView(UiKit.button(this, "Save and use " + selected.label.substringBefore(" (")) { save(true) })
        form.addView(UiKit.button(this, "Test this key") { test() })
    }

    private fun save(makeActive: Boolean) {
        val typed = keyInput?.text?.toString().orEmpty()
        if (typed.isNotBlank() && !AiSettings.looksLikeKey(typed)) {
            Toast.makeText(this, "That is not an API key. Clear the box and paste only the key.", Toast.LENGTH_LONG).show()
            keyInput?.setText("")
            return
        }
        AiSettings.setKey(this, selected, keyInput?.text?.toString().orEmpty())
        AiSettings.setModel(this, selected, modelInput?.text?.toString().orEmpty())
        imageModelInput?.let { AiSettings.setImageModel(this, selected, it.text?.toString().orEmpty()) }
        urlInput?.let { AiSettings.setBaseUrl(this, selected, it.text?.toString().orEmpty()) }
        if (makeActive) AiSettings.setActive(this, selected)
        Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show()
        render()
    }

    private fun test() {
        save(false)
        result.text = "Testing ..."
        lifecycleScope.launch {
            val r = AiClient.test(this@AiProvidersActivity, selected)
            result.text = if (r.ok) "Works: " + r.text!!.take(60) else "Failed: " + r.error
        }
    }
}
