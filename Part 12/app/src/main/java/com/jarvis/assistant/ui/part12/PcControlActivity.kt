package com.jarvis.assistant.ui.part12

import android.os.Bundle
import android.text.InputType
import android.widget.EditText
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.pc.PcBridgeService
import com.jarvis.assistant.pro.PhoneLink
import com.jarvis.assistant.util.ThemeManager
import kotlinx.coroutines.launch
import org.json.JSONObject

/** Settings > PC Control: type the 6-digit code shown by the JARVIS PC window. The phone finds the PC by itself. */
class PcControlActivity : AppCompatActivity() {

    private lateinit var codeInput: EditText
    private lateinit var status: TextView
    private lateinit var info: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        val col = UiKit.page(this, "PC Control")
        col.addView(UiKit.label(this,
            "1. On the PC run JARVIS-PC-Agent.exe (from the Part 12 release).\n" +
                "2. Type the 6-digit code from its window here. Phone and PC must be on the same Wi-Fi.\n" +
                "After that both sides start by themselves and stay in the background: the phone controls the PC, " +
                "and the PC can send messages or questions to the phone.", 13f, muted = true))
        val card = UiKit.card(this)
        card.addView(UiKit.label(this, "6-digit code", 13f, muted = true))
        codeInput = UiKit.input(this, "123456", PhoneLink.code(this)).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            textSize = 26f
            filters = arrayOf(android.text.InputFilter.LengthFilter(7))
        }
        card.addView(codeInput)
        card.addView(UiKit.button(this, "Connect") { connect() })
        status = UiKit.label(this, "", 13f)
        card.addView(status)
        col.addView(card)

        val state = UiKit.card(this)
        info = UiKit.label(this, "", 13f)
        state.addView(info)
        state.addView(UiKit.button(this, "Test connection") { test() })
        state.addView(UiKit.button(this, "Disconnect this PC") {
            PcBridgeService.stop(this)
            PhoneLink.clear(this)
            refresh()
        })
        col.addView(state)
        refresh()
    }

    private fun refresh() {
        info.text = if (PhoneLink.isConfigured(this))
            "Paired with " + PhoneLink.pcName(this).ifEmpty { "your PC" } + " (" + PhoneLink.host(this) + ")"
        else "Not paired yet."
    }

    private fun connect() {
        status.text = "Looking for your PC ..."
        lifecycleScope.launch {
            val err = PhoneLink.pairWithCode(this@PcControlActivity, codeInput.text.toString())
            if (err == null) {
                status.text = "Connected."
                PcBridgeService.start(this@PcControlActivity)
            } else status.text = err
            refresh()
        }
    }

    private fun test() {
        status.text = "Testing ..."
        lifecycleScope.launch {
            val r = PhoneLink.call(this@PcControlActivity, "/info", JSONObject(), 12L)
            status.text = if (r.ok) "PC answered: " + JSONObject(r.text).optString("name") + " · " + JSONObject(r.text).optString("system") else r.text
        }
    }
}
