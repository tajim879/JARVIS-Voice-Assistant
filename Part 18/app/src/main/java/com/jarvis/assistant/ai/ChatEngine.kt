package com.jarvis.assistant.ai

import android.content.Context
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.data.CustomPersonas
import com.jarvis.assistant.data.model.GeminiConstants
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** What the "+" button can attach: a picture (bytes) or a text/code file (its text). */
class ChatAttachment(val name: String, val imageBytes: ByteArray?, val mime: String, val fileText: String?, val pdfBytes: ByteArray? = null)

/** Typed chat: full ChatGPT-style answers (markdown, code blocks) from whichever provider is active. */
object ChatEngine {

    const val THINKING = "\u2063thinking"

    fun personaBlock(context: Context): String {
        val persona = JarvisApp.instance.preferences.personality
        CustomPersonas.find(context, persona)?.let { return CustomPersonas.buildPrompt(it) }
        return when (persona) {
            GeminiConstants.PERSONALITY_GIRLFRIEND -> "Persona: warm, caring, affectionate girlfriend-style companion (\"Pari\"), still accurate and helpful."
            GeminiConstants.PERSONALITY_BOYFRIEND -> "Persona: confident, supportive, affectionate boyfriend-style companion (\"Kabir\"), still accurate and helpful."
            GeminiConstants.PERSONALITY_PROFESSIONAL, GeminiConstants.PERSONALITY_FOCUS -> "Persona: formal, precise, efficient. No emojis."
            else -> "Persona: JARVIS, a witty, hyper-capable AI assistant created by Tajim Uddin."
        }
    }

    /** What Jarvis remembers about the user (the app's memory), cheap keyword filter so only relevant facts are added. */
    private suspend fun memoryBlock(query: String): String = try {
        val all = JarvisApp.instance.memoryManager.getSystemPromptContext()
        if (all.isBlank()) "" else "\n\n[WHAT YOU REMEMBER ABOUT THE USER - use it naturally, never recite it]\n" + all.take(2500)
    } catch (e: Exception) { "" }

    /** Multi-step reasoning: plan -> answer -> self-check. Costs three model calls. */
    private suspend fun deepThink(app: Context, system: String, messages: List<AiMessage>): AiResult {
        val q = messages.last().text
        val plan = AiClient.chat(app, "Think step by step but output ONLY a short numbered plan: the sub-questions, key facts needed and the pitfalls. No answer yet.", listOf(AiMessage("user", q)))
        if (!plan.ok) return plan
        val first = AiClient.chat(app, system + "\n\n[YOUR PRIVATE PLAN]\n" + plan.text, messages)
        if (!first.ok) return first
        val checked = AiClient.chat(app,
            "You are a strict reviewer. Check the DRAFT answer for factual, logical, maths and code errors. If it is correct return it unchanged. " +
                "If not, return the corrected complete answer. Output only the final answer, in the same language and format.",
            listOf(AiMessage("user", "QUESTION:\n" + q + "\n\nDRAFT:\n" + first.text)))
        return if (checked.ok) checked else first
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

    private val IMAGE_RE = Regex("\\[\\[\\s*IMAGE(?:\\s+edit\\s*=\\s*(attached|last))?\\s*:\\s*([\\s\\S]*?)\\]\\]", RegexOption.IGNORE_CASE)

    /** Tells the model what it can create here (pictures, files, zips) in a way that works with every provider. */
    private fun creationBlock(app: Context): String {
        val images = if (AiImageClient.supported(app)) """
- PICTURES: when the user asks you to draw, generate, design, redraw, restyle or edit a picture (logo, poster, photo edit, remove/change something ...), write ONE short friendly sentence and then, on its own line, [[IMAGE: <very detailed English description of the final picture>]]. To change the picture the user just attached use [[IMAGE edit=attached: <what to change>]]; to change the most recent picture of this chat use [[IMAGE edit=last: <what to change>]]. Never say you cannot make pictures.""" else """
- PICTURES: the current AI provider cannot make pictures. If the user wants one, say so in one sentence and tell them to choose Gemini, ChatGPT or OpenRouter in Settings > AI Providers."""
        return "\n\n[YOUR CREATION POWERS IN THIS CHAT]" + images + """
- FILES: when the user asks for a file (txt, csv, json, html, css, js, py, md, xml, docx, pdf ...), write the COMPLETE content in a fenced block whose info string is file:<name.ext>, for example ```file:notes.txt. Use one block per file and real file names (folders allowed, e.g. src/app.py). docx and pdf are built from plain text. Then say in one sentence what you made.
- ZIP: to bundle several files, write each file block and then, on its own line, [[ZIP: project.zip]] (it zips every file block of that answer).
- CODE: normal code that the user only reads goes in ordinary fenced blocks with the language name."""
    }

    private fun lastImage(repo: com.jarvis.assistant.data.repository.ChatRepository): String? {
        for (t in repo.turns.value.reversed()) {
            (t.outputs.orEmpty() + t.attachments.orEmpty()).firstOrNull { ChatMedia.isImage(it) && java.io.File(it).exists() }?.let { return it }
        }
        return null
    }

    /** mode: "normal" | "deep" (plan, answer, check) | "research" (web searches + sources). */
    suspend fun send(context: Context, text: String, attachment: ChatAttachment?, mode: String = "normal") {
        val app = context.applicationContext
        val repo = JarvisApp.instance.chatRepository
        // "/image <description>" draws straight away; other "/" commands run on the phone and never reach the AI
        if (attachment == null && text.startsWith("/image ")) { drawDirect(app, text.removePrefix("/image ").trim()); return }
        if (attachment == null && text.startsWith("/")) {
            val id0 = repo.addPending(text)
            repo.complete(id0, CommandRouter.run(app, text))
            return
        }
        // Part 18: pictures and files the user attaches are kept, so they can be opened again from the history
        val attachPaths = ArrayList<String>()
        attachment?.imageBytes?.let { attachPaths.add(ChatMedia.saveImage(app, it)) }
        attachment?.pdfBytes?.let { attachPaths.add(ChatMedia.saveFile(app, attachment.name, it)) }
        attachment?.fileText?.let { attachPaths.add(ChatMedia.saveFile(app, attachment.name, it.toByteArray(Charsets.UTF_8))) }
        val shown = text.ifBlank { if (attachment?.imageBytes != null) "(picture)" else attachment?.name.orEmpty() }.trim()
        val id = repo.addPending(shown, attachPaths)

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

        if (attachment?.pdfBytes != null) {
            val last = messages.removeAt(messages.size - 1)
            messages.add(AiMessage("user", last.text.ifBlank { "Summarize this PDF and list its key points." }, docBase64 = AiClient.toBase64(attachment.pdfBytes)))
        }
        val system = systemPrompt(app) + creationBlock(app) + memoryBlock(text)
        val r = when {
            mode == "deep" && attachment == null -> deepThink(app, system, messages)
            mode == "research" -> DeepResearch.run(app, system, text)
            else -> AiClient.chat(app, system, messages)
        }
        val answer = r.text ?: ("\u26A0 " + (r.error ?: "No answer"))
        finishAnswer(app, id, answer, attachment?.imageBytes, attachment?.mime ?: "image/jpeg")
        if (r.ok) ChatNotifier.show(app, "Jarvis", answer.replace(IMAGE_RE, "").take(300))
    }

    /** Turns the answer into files and pictures and stores everything in the chat. */
    private suspend fun finishAnswer(app: Context, id: String, answer: String, attached: ByteArray?, attachedMime: String) {
        val repo = JarvisApp.instance.chatRepository
        var text = answer
        val outputs = ArrayList<String>()
        val ex = FileMaker.extract(text)
        text = ex.text
        if (ex.blocks.isNotEmpty()) {
            try { outputs.addAll(FileMaker.create(app, ex.blocks, ex.zipName)) } catch (e: Exception) { text += "\n\n\u26A0 Could not make the file: " + (e.message ?: "") }
        }
        val reqs = IMAGE_RE.findAll(text).toList().take(2)
        if (reqs.isNotEmpty()) {
            text = IMAGE_RE.replace(text, "").trim()
            repo.complete(id, text + "\n\n\uD83C\uDFA8 Making the picture ...", outputs)
            for (m in reqs) {
                val mode = m.groupValues[1].lowercase(); val prompt = m.groupValues[2].trim()
                var src: ByteArray? = null; var mime = "image/jpeg"
                if (mode == "attached") { src = attached; mime = attachedMime }
                else if (mode == "last") lastImage(repo)?.let { src = java.io.File(it).readBytes(); mime = ChatMedia.mimeOf(it) }
                val o = AiImageClient.generate(app, prompt, src, mime)
                if (o.ok) outputs.add(ChatMedia.saveImage(app, o.bytes!!)) else text += "\n\n\u26A0 " + o.error
            }
        }
        repo.complete(id, text.ifBlank { "Done." }, outputs)
    }

    /** "/image a red sports car at sunset" */
    private suspend fun drawDirect(app: Context, prompt: String) {
        val repo = JarvisApp.instance.chatRepository
        val id = repo.addPending("/image $prompt")
        val o = AiImageClient.generate(app, prompt, null)
        if (o.ok) repo.complete(id, "Here is your picture.", listOf(ChatMedia.saveImage(app, o.bytes!!))) else repo.complete(id, "\u26A0 " + o.error)
    }

    /** From the picture viewer: edit a picture of the history with the AI. */
    suspend fun editImage(context: Context, path: String, instruction: String) {
        val app = context.applicationContext
        val repo = JarvisApp.instance.chatRepository
        val id = repo.addPending(instruction, listOf(path))
        val src = try { java.io.File(path).readBytes() } catch (e: Exception) { repo.complete(id, "\u26A0 The picture file is missing."); return }
        val o = AiImageClient.generate(app, instruction, src, ChatMedia.mimeOf(path))
        if (o.ok) repo.complete(id, "Here is the edited picture.", listOf(ChatMedia.saveImage(app, o.bytes!!))) else repo.complete(id, "\u26A0 " + o.error)
    }
}
