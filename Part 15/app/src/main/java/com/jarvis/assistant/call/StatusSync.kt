package com.jarvis.assistant.call

import android.content.Context
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.pro.PhoneLink
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/** Keeps the home-screen widget and the PC window in step with the "Now I am ..." choice. */
object StatusSync {
    fun onChanged(context: Context) {
        val app = context.applicationContext
        try { StatusWidgetProvider.refreshAll(app) } catch (e: Exception) { }
        pushToPc(app)
    }

    fun pushToPc(app: Context) {
        if (!PhoneLink.isConfigured(app)) return
        JarvisApp.instance.appScope.launch {
            val state = JSONObject()
                .put("statuses", JSONArray(CallAssistantStore.statuses(app)))
                .put("selected", CallAssistantStore.selected(app) ?: "")
                .put("assistant", CallAssistantStore.isEnabled(app))
            PhoneLink.call(app, "/state", JSONObject().put("state", state), 10L)
        }
    }
}
