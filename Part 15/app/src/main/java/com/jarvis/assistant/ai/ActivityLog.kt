package com.jarvis.assistant.ai

import android.content.Context
import org.json.JSONArray

/** Activity history: what Jarvis did for you (PC actions, calls handled, commands, plugin installs). Newest first, last 150. */
object ActivityLog {
    private fun p(c: Context) = c.applicationContext.getSharedPreferences("jarvis_activity", Context.MODE_PRIVATE)

    @Synchronized
    fun add(c: Context, text: String) {
        val l = (listOf(System.currentTimeMillis().toString() + "|" + text.take(160)) + lines(c)).take(150)
        p(c).edit().putString("l", JSONArray(l).toString()).apply()
    }
    fun lines(c: Context): List<String> = try { val a = JSONArray(p(c).getString("l", "[]")); (0 until a.length()).map { a.getString(it) } } catch (e: Exception) { emptyList() }
    fun clear(c: Context) = p(c).edit().remove("l").apply()
}
