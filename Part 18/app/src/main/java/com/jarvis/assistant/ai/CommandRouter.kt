package com.jarvis.assistant.ai

import android.content.Context
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.call.CallAssistantStore
import com.jarvis.assistant.pro.JvaPlugins
import com.jarvis.assistant.pro.PhoneLink
import com.jarvis.assistant.routine.Routine
import com.jarvis.assistant.routine.RoutineStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar
import java.util.concurrent.TimeUnit

/** Universal command interface: type "/" commands in chat. They run on the phone (no AI call unless the command needs one). */
object CommandRouter {
    private fun p(c: Context) = c.getSharedPreferences("jarvis_notes_tasks", Context.MODE_PRIVATE)
    private fun list(c: Context, key: String): MutableList<String> = try { val a = JSONArray(p(c).getString(key, "[]")); (0 until a.length()).map { a.getString(it) }.toMutableList() } catch (e: Exception) { mutableListOf() }
    private fun save(c: Context, key: String, l: List<String>) = p(c).edit().putString(key, JSONArray(l).toString()).apply()

    val HELP = """
Commands (type them in chat):
/remember <fact>      save something about you
/memory <word>        search what I remember
/status <option|off>  set "Now I am ..." (e.g. /status Sleeping)
/remind HH:mm <text>  one-time reminder today/tomorrow
/schedule HH:mm <task>  Jarvis DOES the task at that time (add 'daily' at the end to repeat)
/note <text>   /notes   /notes clear
/todo add <task>   /todo   /todo done <number>
/image <picture description>   draw a picture
/gallery               all pictures and files of this chat
/weather <city>
/translate <language> <text>
/summarize <web address>
/pc lock | sleep | mute | volup | voldown | clip
/plugins              list installed plugins
""".trim()

    suspend fun run(c: Context, line: String): String {
        val parts = line.trim().removePrefix("/").split(Regex("\\s+"), limit = 2)
        val cmd = parts[0].lowercase(); val arg = parts.getOrElse(1) { "" }.trim()
        return try {
            when (cmd) {
                "help", "?" -> HELP
                "remember" -> if (arg.isBlank()) "Usage: /remember <fact>" else JarvisApp.instance.memoryManager.rememberFact(arg)
                "memory" -> { val all = JarvisApp.instance.memoryManager.getSystemPromptContext(); val hits = all.lines().filter { arg.isBlank() || it.contains(arg, true) }.take(20); if (hits.isEmpty()) "Nothing found." else hits.joinToString("\n") }
                "status" -> {
                    val all = CallAssistantStore.statuses(c)
                    if (arg.isBlank() || arg.equals("off", true) || arg.equals("free", true)) { CallAssistantStore.setSelected(c, null); "Now I am: free. Calls ring you." }
                    else { val m = all.firstOrNull { it.equals(arg, true) } ?: run { CallAssistantStore.addStatus(c, arg); arg }; CallAssistantStore.setSelected(c, m); "Now I am: $m" }
                }
                "remind" -> remind(c, arg)
                "schedule" -> schedule(c, arg)
                "note" -> if (arg.isBlank()) "Usage: /note <text>" else { val l = list(c, "notes"); l.add(0, java.text.SimpleDateFormat("dd MMM HH:mm", java.util.Locale.getDefault()).format(java.util.Date()) + "  " + arg); save(c, "notes", l.take(200)); "Saved." }
                "notes" -> if (arg == "clear") { save(c, "notes", emptyList()); "Notes cleared." } else list(c, "notes").take(30).joinToString("\n").ifBlank { "No notes yet." }
                "todo" -> todo(c, arg)
                "gallery" -> { c.startActivity(android.content.Intent(c, com.jarvis.assistant.ui.part12.ChatGalleryActivity::class.java).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)); "Opening your pictures and files." }
                "weather" -> if (arg.isBlank()) "Usage: /weather <city>" else WeatherTool.get(arg)
                "translate" -> translate(c, arg)
                "summarize" -> summarize(c, arg)
                "pc" -> pc(c, arg)
                "plugins" -> JvaPlugins.list(c).joinToString("\n") { "- " + it.name + " (" + it.category + ")" }.ifBlank { "No plugins installed." }
                else -> "Unknown command /$cmd. Type /help."
            }
        } catch (e: Exception) { "Command failed: " + (e.message ?: e.javaClass.simpleName) }
    }

    private fun remind(c: Context, arg: String): String {
        val m = Regex("^(\\d{1,2}):(\\d{2})\\s+(.+)$").find(arg) ?: return "Usage: /remind 18:30 call mom"
        val h = m.groupValues[1].toInt(); val min = m.groupValues[2].toInt()
        if (h > 23 || min > 59) return "That is not a time."
        val cal = Calendar.getInstance().apply { set(Calendar.HOUR_OF_DAY, h); set(Calendar.MINUTE, min); set(Calendar.SECOND, 0) }
        if (cal.timeInMillis <= System.currentTimeMillis()) cal.add(Calendar.DAY_OF_YEAR, 1)
        RoutineStore.put(c, Routine("once_" + RoutineStore.newId(), "reminder", "Reminder", setOf(cal.get(Calendar.DAY_OF_WEEK)), h * 60 + min, 0, "", m.groupValues[3], 0, true))
        return "Reminder set for " + RoutineStore.fmt(h * 60 + min) + (if (cal.get(Calendar.DAY_OF_YEAR) != Calendar.getInstance().get(Calendar.DAY_OF_YEAR)) " tomorrow" else " today") + ": " + m.groupValues[3]
    }

    private fun schedule(c: Context, arg0: String): String {
        val m = Regex("^(\\d{1,2}):(\\d{2})\\s+(.+)$").find(arg0) ?: return "Usage: /schedule 18:30 call Rahim   (add 'daily' at the end to repeat every day)"
        val h = m.groupValues[1].toInt(); val min = m.groupValues[2].toInt()
        if (h > 23 || min > 59) return "That is not a time."
        var text = m.groupValues[3].trim(); var repeat = "none"
        if (text.endsWith(" daily", true)) { repeat = "daily"; text = text.dropLast(6).trim() } else if (text.endsWith(" weekly", true)) { repeat = "weekly"; text = text.dropLast(7).trim() }
        val cal = Calendar.getInstance().apply { set(Calendar.HOUR_OF_DAY, h); set(Calendar.MINUTE, min); set(Calendar.SECOND, 0) }
        if (cal.timeInMillis <= System.currentTimeMillis()) cal.add(Calendar.DAY_OF_YEAR, 1)
        com.jarvis.assistant.pro.ScheduleManager.create(c, "task", text, cal.timeInMillis, repeat)
        return "Scheduled for " + java.text.SimpleDateFormat("EEE d MMM HH:mm", java.util.Locale.getDefault()).format(cal.time) + (if (repeat != "none") " ($repeat)" else "") + ": " + text
    }

    private fun todo(c: Context, arg: String): String {
        val l = list(c, "todo")
        return when {
            arg.startsWith("add ") -> { l.add(arg.removePrefix("add ").trim()); save(c, "todo", l); "Added. You have " + l.size + " task(s)." }
            arg.startsWith("done ") -> { val i = arg.removePrefix("done ").trim().toIntOrNull(); if (i == null || i < 1 || i > l.size) "Give the task number." else { val t = l.removeAt(i - 1); save(c, "todo", l); "Done: $t" } }
            else -> if (l.isEmpty()) "No tasks. Add one with /todo add <task>." else l.mapIndexed { i, t -> (i + 1).toString() + ". " + t }.joinToString("\n")
        }
    }

    private suspend fun translate(c: Context, arg: String): String {
        val sp = arg.split(Regex("\\s+"), limit = 2)
        if (sp.size < 2) return "Usage: /translate Bangla Good morning"
        val r = AiClient.chat(c, "Translate the user's text to ${sp[0]}. Output only the translation.", listOf(AiMessage("user", sp[1])), strong = false)
        return r.text ?: ("Translation failed: " + r.error)
    }

    private suspend fun summarize(c: Context, url: String): String {
        if (!url.startsWith("http")) return "Usage: /summarize https://..."
        val text = withContext(Dispatchers.IO) {
            try {
                val http = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).readTimeout(20, TimeUnit.SECONDS).build()
                http.newCall(Request.Builder().url(url).header("User-Agent", "Mozilla/5.0").build()).execute().use { r ->
                    val html = r.body?.string().orEmpty()
                    html.replace(Regex("(?is)<(script|style|noscript)[^>]*>.*?</\\1>"), " ").replace(Regex("(?s)<[^>]+>"), " ").replace(Regex("&nbsp;|&amp;|&#\\d+;"), " ").replace(Regex("\\s+"), " ").take(14_000)
                }
            } catch (e: Exception) { "" }
        }
        if (text.length < 200) return "I could not read that page."
        val r = AiClient.chat(c, "Summarize this web page in 6 short bullet points, then one line saying how trustworthy it looks (author, date, sources).", listOf(AiMessage("user", text)), strong = false)
        return r.text ?: ("Summary failed: " + r.error)
    }

    private suspend fun pc(c: Context, arg: String): String {
        if (!PhoneLink.isConfigured(c)) return "Pair a PC first (Settings > PC Control)."
        if (arg == "clip") { val r = PhoneLink.call(c, "/clipboard/get", JSONObject(), 20L); return if (r.ok) JSONObject(r.text).optString("text").ifBlank { "(empty)" } else r.text }
        if (arg !in listOf("lock", "sleep", "mute", "volup", "voldown")) return "Usage: /pc lock | sleep | mute | volup | voldown | clip"
        val r = PhoneLink.call(c, "/power", JSONObject().put("action", arg), 20L)
        return if (r.ok) JSONObject(r.text).optString("message") else r.text
    }
}
