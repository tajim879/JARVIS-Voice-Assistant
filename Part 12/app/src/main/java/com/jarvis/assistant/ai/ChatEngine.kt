package com.jarvis.assistant.ai

import android.content.Context
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.data.model.GeminiConstants
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** What the "+" button can attach: a picture (bytes) or a text/code file (its text). */
class ChatAttachment(val name: String, val imageBytes: ByteArray?, val mime: String, val fileText: String?)

/** Typed chat: full ChatGPT-style answers (markdown, code blocks) from whichever provider is active. */
object ChatEngine {

    const val THINKING = "\u2063thinking"

    private fun personaBlock(context: Context): String {
        val persona = JarvisApp.instance.preferences.personality
        CustomPersonas.find(context, persona)?.let { return CustomPersonas.buildPrompt(it) }
        return when (persona) {
            GeminiConstants.PERSONALITY_GIRLFRIEND -> "Persona: warm, caring, affectionate girlfriend-style companion (\"Pari\"), still accurate and helpful."
            GeminiConstants.PERSONALITY_BOYFRIEND -> "Persona: confident, supportive, affectionate boyfriend-style companion (\"Kabir\"), still accurate and helpful."
            GeminiConstants.PERSONALITY_PROFESSIONAL, GeminiConstants.PERSONALITY_FOCUS -> "Persona: formal, precise, efficient. No emojis."
            else -> "Persona: JARVIS, a witty, hyper-capable AI assistant created by Tajim Uddin."
        }
    }

    fun systemPrompt(context: Context): String {
        val prefs = JarvisApp.instance.preferences
        val date = SimpleDateFormat("EEEE, d MMMM yyyy HH:mm", Locale.getDefault()).format(Date())
        val lang = prefs.language.let { if (it.equals("Auto", true)) "the language the user writes in" else it }
        return """
You are JARVIS inside a chat screen. Answer like a top AI chat assistant (ChatGPT style):
- Be complete, accurate and well organised. Use Markdown: short headings, bullet lists, **bold** for key terms.
- ALWAYS put code in fenced code blocks with the language name, e.g. ```python ... ```. Give full working code, not fragments, and add a short explanation after it.
- For maths show the steps. For comparisons use short lists.
- Reply in $lang. The user's name is ${prefs.userName}. Now: $date.
${personaBlock(context)}

${SystemKnowledge.build(context)}
""".trimIndent()
    }

    suspend fun send(context: Context, text: String, attachment: ChatAttachment?) {
        val app = context.applicationContext
        val repo = JarvisApp.instance.chatRepository
        val shown = buildString {
            if (attachment != null) append("\uD83D\uDCCE ").append(attachment.name).append('\n')
            append(text)
        }.trim()
        val id = repo.addPending(shown)

        val history = repo.turns.value
            .filter { it.id != id && it.jarvisResponse != THINKING && !it.jarvisResponse.startsWith("(") && !it.jarvisResponse.startsWith("\u26A0") }
            .takeLast(10)
        val messages = ArrayList<AiMessage>()
        for (t in history) {
            messages.add(AiMessage("user", t.userTranscript))
            messages.add(AiMessage("assistant", t.jarvisResponse))
        }
        val body = StringBuilder(text)
        if (attachment?.fileText != null) {
            body.append("\n\n[Attached file: ").append(attachment.name).append("]\n").append(attachment.fileText.take(60_000))
        }
        val image = attachment?.imageBytes?.let { AiClient.toBase64(it) }
        messages.add(AiMessage("user", body.toString().ifBlank { "Describe this picture." }, image, attachment?.mime ?: "image/jpeg"))

        val r = AiClient.chat(app, systemPrompt(app), messages)
        val answer = r.text ?: ("\u26A0 " + (r.error ?: "No answer"))
        repo.complete(id, answer)
        if (r.ok) ChatNotifier.show(app, "Jarvis", answer)
    }
}
