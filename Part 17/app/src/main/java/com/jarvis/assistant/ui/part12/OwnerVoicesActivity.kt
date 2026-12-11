package com.jarvis.assistant.ui.part12

import android.Manifest
import android.os.Bundle
import android.widget.LinearLayout
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.audio.OwnerVoices
import com.jarvis.assistant.util.ThemeManager

/** Settings > Owner voices (up to 3). Jarvis answers only these voices. */
class OwnerVoicesActivity : AppCompatActivity() {
    private lateinit var col: LinearLayout
    private val mic = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        col = UiKit.page(this, "Owner voices")
        render()
    }

    private fun render() {
        col.removeAllViews()
        col.addView(UiKit.label(this, "Voice Match: up to 3 people can give Jarvis commands. Any other voice, a song or a TV gets no answer. " +
            "Choose an owner, tap Start, and say each phrase while the words light up. Do it in a quiet place.", 12f, muted = true))
        col.addView(OwnerVoiceStep(this, { mic.launch(Manifest.permission.RECORD_AUDIO) }, { render() }).build())
        if (OwnerVoices.count(this) == 0) col.addView(UiKit.label(this, "No owner recorded: Jarvis answers every voice.", 12f, muted = true))
    }
}
