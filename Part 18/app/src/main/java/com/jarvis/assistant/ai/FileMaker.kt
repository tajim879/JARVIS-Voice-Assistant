package com.jarvis.assistant.ai

import android.content.Context
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import java.io.ByteArrayOutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/**
 * Chat can make real files. The AI writes a fenced block whose info string is  file:name.ext  and optionally a line  [[ZIP: name.zip]].
 * Text files are written as they are, .pdf and .docx are built from the text, .zip bundles every file of the answer.
 */
object FileMaker {
    class Block(val name: String, val content: String)
    class Extracted(val text: String, val blocks: List<Block>, val zipName: String?)

    private val FENCE = Regex("```file:([^\\n`]+)\\n([\\s\\S]*?)```")
    private val ZIP = Regex("\\[\\[\\s*ZIP\\s*:\\s*([^\\]\\n]+?)\\s*\\]\\]", RegexOption.IGNORE_CASE)

    private fun cleanName(n: String): String {
        val parts = n.trim().replace('\\', '/').split('/').filter { it.isNotBlank() && it != "." && it != ".." }.map { it.replace(Regex("[^A-Za-z0-9._ -]"), "_") }
        return parts.joinToString("/").take(100).ifBlank { "file.txt" }
    }

    private fun langOf(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
        "py" -> "python"; "js" -> "javascript"; "kt" -> "kotlin"; "java" -> "java"; "html", "htm" -> "html"; "css" -> "css"; "json" -> "json"
        "sh" -> "bash"; "md" -> "markdown"; "csv", "txt" -> "text"; "xml" -> "xml"; "c" -> "c"; "cpp" -> "cpp"; "bat" -> "bat"; "ps1" -> "powershell"; else -> ""
    }

    /** Turns file blocks into normal code blocks (so they show with a Copy button) and remembers them. */
    fun extract(answer: String): Extracted {
        val blocks = ArrayList<Block>()
        var text = FENCE.replace(answer) { m ->
            val name = cleanName(m.groupValues[1]); val body = m.groupValues[2].trimEnd('\n')
            blocks.add(Block(name, body))
            "\uD83D\uDCC4 **" + name + "**\n```" + langOf(name) + "\n" + body + "\n```"
        }
        var zip: String? = null
        ZIP.find(text)?.let { zip = cleanName(it.groupValues[1]).let { n -> if (n.endsWith(".zip", true)) n else "$n.zip" } }
        text = ZIP.replace(text, "").trim()
        return Extracted(text, blocks, zip)
    }

    /** Creates the files on the phone and returns their paths. */
    fun create(c: Context, blocks: List<Block>, zipName: String?): List<String> {
        val out = ArrayList<String>()
        val bytesByName = LinkedHashMap<String, ByteArray>()
        for (b in blocks) {
            val ext = b.name.substringAfterLast('.', "").lowercase()
            val bytes = when (ext) { "pdf" -> pdf(b.content); "docx" -> docx(b.content); else -> b.content.toByteArray(Charsets.UTF_8) }
            bytesByName[b.name] = bytes
            if (zipName == null) out.add(ChatMedia.saveFile(c, b.name.substringAfterLast('/'), bytes))
        }
        if (zipName != null && bytesByName.isNotEmpty()) {
            val bo = ByteArrayOutputStream()
            ZipOutputStream(bo).use { z -> for ((n, d) in bytesByName) { z.putNextEntry(ZipEntry(n)); z.write(d); z.closeEntry() } }
            out.add(ChatMedia.saveFile(c, zipName.substringAfterLast('/'), bo.toByteArray()))
        }
        return out
    }

    /** Plain text on A4 pages. */
    fun pdf(text: String): ByteArray {
        val doc = PdfDocument()
        val paint = Paint().apply { textSize = 11f; typeface = Typeface.MONOSPACE; isAntiAlias = true }
        val pageW = 595; val pageH = 842; val margin = 40f; val lineH = 15f
        val maxChars = ((pageW - 2 * margin) / (paint.measureText("M"))).toInt().coerceAtLeast(20)
        val lines = ArrayList<String>()
        for (raw in text.split("\n")) { var l = raw.replace("\t", "    "); if (l.isEmpty()) lines.add("") else while (l.isNotEmpty()) { lines.add(l.take(maxChars)); l = l.drop(maxChars) } }
        val perPage = ((pageH - 2 * margin) / lineH).toInt()
        var i = 0; var pageNo = 1
        do {
            val page = doc.startPage(PdfDocument.PageInfo.Builder(pageW, pageH, pageNo++).create())
            var y = margin + lineH
            var n = 0
            while (i < lines.size && n < perPage) { page.canvas.drawText(lines[i], margin, y, paint); y += lineH; i++; n++ }
            doc.finishPage(page)
        } while (i < lines.size)
        val bo = ByteArrayOutputStream(); doc.writeTo(bo); doc.close()
        return bo.toByteArray()
    }

    /** A minimal valid Word document: one paragraph per line. */
    fun docx(text: String): ByteArray {
        fun esc(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        val paras = text.split("\n").joinToString("") { "<w:p><w:r><w:t xml:space=\"preserve\">" + esc(it) + "</w:t></w:r></w:p>" }
        val bo = ByteArrayOutputStream()
        ZipOutputStream(bo).use { z ->
            fun put(n: String, s: String) { z.putNextEntry(ZipEntry(n)); z.write(s.toByteArray(Charsets.UTF_8)); z.closeEntry() }
            put("[Content_Types].xml", "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/></Types>")
            put("_rels/.rels", "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>")
            put("word/document.xml", "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body>$paras</w:body></w:document>")
        }
        return bo.toByteArray()
    }
}
