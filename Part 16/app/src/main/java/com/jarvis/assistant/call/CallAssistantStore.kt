package com.jarvis.assistant.call

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** Settings + log of the call assistant ("answer calls for me"). */
object CallAssistantStore {
    private const val PREFS = "jarvis_call_assistant"
    val DEFAULT_STATUSES = listOf("Sleeping", "Eating", "Playing", "Studying", "Working", "Driving", "In a meeting", "Praying")
    const val DEFAULT_QUESTION = "Who are you and why are you calling?"
    /** Part 16: the default option. Jarvis answers, asks the question and forwards the caller's message to you; it does NOT claim you are busy with something. */
    const val NOTHING = "Nothing"

    class Fav(val name: String, val number: String)
    class LogEntry(val time: Long, val number: String, val status: String, val reason: String, val language: String)

    private fun p(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun isEnabled(c: Context) = p(c).getBoolean("enabled", false)
    fun setEnabled(c: Context, v: Boolean) = p(c).edit().putBoolean("enabled", v).apply()

    fun question(c: Context): String = p(c).getString("question", DEFAULT_QUESTION)?.ifBlank { DEFAULT_QUESTION } ?: DEFAULT_QUESTION
    fun setQuestion(c: Context, q: String) = p(c).edit().putString("question", q.trim()).apply()

    // ---- favorites: these callers always ring directly, no question
    fun favorites(c: Context): List<Fav> {
        val out = ArrayList<Fav>()
        try {
            val a = JSONArray(p(c).getString("favs", "[]"))
            for (i in 0 until a.length()) out.add(Fav(a.getJSONObject(i).optString("n"), a.getJSONObject(i).optString("p")))
        } catch (e: Exception) { }
        return out
    }
    private fun saveFavs(c: Context, l: List<Fav>) {
        val a = JSONArray(); l.forEach { a.put(JSONObject().put("n", it.name).put("p", it.number)) }
        p(c).edit().putString("favs", a.toString()).apply()
    }
    fun addFavorite(c: Context, name: String, number: String) {
        if (digits(number).length < 5) return
        val l = favorites(c).filter { digits(it.number) != digits(number) }.toMutableList()
        l.add(Fav(name.ifBlank { number }, number)); saveFavs(c, l)
    }
    fun removeFavorite(c: Context, number: String) = saveFavs(c, favorites(c).filter { digits(it.number) != digits(number) })

    fun digits(n: String): String = n.filter { it.isDigit() }
    /** Compares the last 9 digits so +880 / 0 prefixes do not matter. */
    fun isFavorite(c: Context, number: String): Boolean {
        val d = digits(number).takeLast(9)
        if (d.length < 5) return false
        return favorites(c).any { digits(it.number).takeLast(9) == d }
    }

    // ---- "Now I am ..." options (one can be selected; tap again to unselect)
    fun statuses(c: Context): List<String> {
        val raw = p(c).getString("statuses", null)
        val l = if (raw == null) DEFAULT_STATUSES else try { val a = JSONArray(raw); (0 until a.length()).map { a.getString(it) } } catch (e: Exception) { DEFAULT_STATUSES }
        return if (l.contains(NOTHING)) l else listOf(NOTHING) + l
    }
    private fun saveStatuses(c: Context, l: List<String>) {
        val a = JSONArray(); l.forEach { a.put(it) }; p(c).edit().putString("statuses", a.toString()).apply()
    }
    fun addStatus(c: Context, s: String) { val t = s.trim().take(24); if (t.isNotEmpty() && statuses(c).none { it.equals(t, true) }) saveStatuses(c, statuses(c) + t) }
    fun removeStatus(c: Context, s: String) {
        if (s == NOTHING) return
        saveStatuses(c, statuses(c).filter { it != s }); if (selected(c) == s) setSelected(c, null)
    }
    /** Before the user ever chooses, "Nothing" is selected. After that the stored choice rules; an empty choice means "no option": calls ring you. */
    fun selected(c: Context): String? = if (!p(c).contains("selected")) NOTHING else p(c).getString("selected", null)?.takeIf { it.isNotBlank() }
    fun setSelected(c: Context, s: String?) {
        p(c).edit().putString("selected", s ?: "").apply()
        StatusSync.onChanged(c)
    }
    /** Tap on an option: select it, or unselect it when it was already selected. */
    fun toggle(c: Context, s: String) = setSelected(c, if (selected(c) == s) null else s)

    // ---- forward the caller's message (as an SMS) to this number, e.g. your second phone. Empty = only notifications.
    fun forwardNumber(c: Context): String = p(c).getString("forward", "") ?: ""
    fun setForwardNumber(c: Context, n: String) = p(c).edit().putString("forward", n.trim()).apply()

    // ---- how to answer: "voice" (speak to the caller) or "sms" (decline the call and send a text; most reliable)
    fun mode(c: Context): String = p(c).getString("mode", "voice") ?: "voice"
    fun setMode(c: Context, m: String) = p(c).edit().putString("mode", if (m == "sms") "sms" else "voice").apply()
    /** When the voice answer could not hear the caller, also send an SMS. */
    fun smsFallback(c: Context): Boolean = p(c).getBoolean("sms_fallback", true)
    fun setSmsFallback(c: Context, v: Boolean) = p(c).edit().putBoolean("sms_fallback", v).apply()

    // ---- step trace for the diagnostics card (newest first, last 40 lines)
    fun trace(c: Context, line: String) {
        val l = (listOf(System.currentTimeMillis().toString() + "|" + line) + traceLines(c)).take(40)
        p(c).edit().putString("trace", JSONArray(l).toString()).apply()
    }
    fun traceLines(c: Context): List<String> = try { val a = JSONArray(p(c).getString("trace", "[]")); (0 until a.length()).map { a.getString(it) } } catch (e: Exception) { emptyList() }
    fun clearTrace(c: Context) = p(c).edit().remove("trace").apply()

    // ---- log (newest first, last 60)
    fun log(c: Context): List<LogEntry> {
        val out = ArrayList<LogEntry>()
        try {
            val a = JSONArray(p(c).getString("log", "[]"))
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                out.add(LogEntry(o.optLong("t"), o.optString("n"), o.optString("s"), o.optString("r"), o.optString("l")))
            }
        } catch (e: Exception) { }
        return out
    }
    fun addLog(c: Context, e: LogEntry) {
        val l = (listOf(e) + log(c)).take(60)
        val a = JSONArray(); l.forEach { a.put(JSONObject().put("t", it.time).put("n", it.number).put("s", it.status).put("r", it.reason).put("l", it.language)) }
        p(c).edit().putString("log", a.toString()).apply()
    }
}
