package com.jarvis.assistant.ui.part12

import android.annotation.SuppressLint
import android.os.Bundle
import android.webkit.WebView
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.pro.JvaPlugins

/** Runs the "html" part of a .jva plugin (a game or small app) in a locked-down WebView: no network, no file access. */
class JvaRunActivity : AppCompatActivity() {

    companion object { const val EXTRA_ID = "jva_id" }

    private var web: WebView? = null

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val html = JvaPlugins.htmlOf(this, intent.getStringExtra(EXTRA_ID).orEmpty())
        if (html == null) { finish(); return }
        val w = WebView(this)
        w.settings.javaScriptEnabled = true
        w.settings.allowFileAccess = false
        w.settings.allowContentAccess = false
        w.settings.blockNetworkLoads = true
        w.setBackgroundColor(0xFF0F1115.toInt())
        w.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
        web = w
        setContentView(w)
    }

    override fun onDestroy() {
        web?.destroy()
        super.onDestroy()
    }
}
