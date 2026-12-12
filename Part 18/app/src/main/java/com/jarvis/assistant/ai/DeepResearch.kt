package com.jarvis.assistant.ai

import android.content.Context
import com.jarvis.assistant.util.WebSearchEngine

/** Deep research: the AI writes 3 search queries, each is searched on the web, then one answer is written with numbered sources. */
object DeepResearch {
    suspend fun run(app: Context, system: String, question: String): AiResult {
        val q = AiClient.chat(app, "Write exactly 3 different short web search queries (max 8 words each) that together answer the user's question. One per line, no numbering, no extra text.",
            listOf(AiMessage("user", question)), strong = false)
        val queries = (if (q.ok) q.text!!.lines().map { it.trim().trim('-', '*', '"', ' ') }.filter { it.length > 3 }.take(3) else emptyList()).ifEmpty { listOf(question.take(120)) }
        val notes = StringBuilder()
        val sources = LinkedHashMap<String, String>()
        for (query in queries) {
            val r = WebSearchEngine.search(query, detailed = false)
            if (r.error != null && r.answer.isBlank()) continue
            notes.append("### ").append(query).append('\n').append(r.answer.take(3500)).append("\n\n")
            for (s in r.sources) if (sources.size < 12) sources.putIfAbsent(s.uri, s.title.ifBlank { s.uri })
        }
        if (notes.isBlank()) return AiResult(null, "The web search returned nothing. Check the internet connection.")
        val list = sources.entries.mapIndexed { i, e -> "[" + (i + 1) + "] " + e.value + " - " + e.key }
        val ans = AiClient.chat(app,
            system + "\n\nYou are doing DEEP RESEARCH. Using ONLY the research notes below, write a complete, well organised answer. " +
                "Mark a claim as (confirmed) when several sources agree and (single source) when only one does; point out conflicts and anything you could not verify. " +
                "Do not invent facts. Finish with a 'Sources' list using the numbers given.",
            listOf(AiMessage("user", "QUESTION:\n$question\n\nRESEARCH NOTES:\n$notes\nSOURCE LIST:\n" + list.joinToString("\n"))))
        return if (ans.ok) AiResult(ans.text + (if (list.isNotEmpty() && !ans.text!!.contains("Sources")) "\n\nSources:\n" + list.joinToString("\n") else ""), null) else ans
    }
}
