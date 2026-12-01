package com.jarvis.assistant.ui.chat

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.BackgroundColorSpan
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.text.style.StyleSpan
import android.text.style.TypefaceSpan
import android.text.method.LinkMovementMethod
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast

/**
 * Turns an AI answer into ChatGPT-style views: headings, bullets, **bold**, *italic*, `inline code`
 * and fenced ``` code blocks with a language label and a Copy button.
 */
object MarkdownRenderer {

    fun render(context: Context, container: LinearLayout, markdown: String, textColor: Int) {
        container.removeAllViews()
        val dp = context.resources.displayMetrics.density
        val parts = splitFences(markdown)
        for ((isCode, lang, body) in parts) {
            if (isCode) container.addView(codeBlock(context, lang, body, dp))
            else if (body.isNotBlank()) container.addView(textBlock(context, body.trim('\n'), textColor, dp))
        }
        if (container.childCount == 0) container.addView(textBlock(context, markdown, textColor, dp))
    }

    private data class Part(val isCode: Boolean, val lang: String, val body: String)

    private fun splitFences(text: String): List<Part> {
        val out = ArrayList<Part>()
        val lines = text.split("\n")
        val buf = StringBuilder()
        var inCode = false
        var lang = ""
        for (line in lines) {
            val t = line.trimStart()
            if (t.startsWith("```")) {
                if (!inCode) {
                    if (buf.isNotEmpty()) out.add(Part(false, "", buf.toString()))
                    buf.setLength(0)
                    inCode = true
                    lang = t.removePrefix("```").trim()
                } else {
                    out.add(Part(true, lang, buf.toString().trimEnd('\n')))
                    buf.setLength(0)
                    inCode = false
                }
            } else {
                buf.append(line).append('\n')
            }
        }
        if (buf.isNotEmpty()) out.add(Part(inCode, if (inCode) lang else "", buf.toString().let { if (inCode) it.trimEnd('\n') else it }))
        return out
    }

    private fun textBlock(context: Context, text: String, color: Int, dp: Float): TextView {
        val sb = SpannableStringBuilder()
        val lines = text.split("\n")
        for ((index, raw) in lines.withIndex()) {
            var line = raw
            var headingScale = 0f
            val h = Regex("^(#{1,4})\\s+(.*)$").find(line)
            if (h != null) {
                headingScale = when (h.groupValues[1].length) { 1 -> 1.35f; 2 -> 1.2f; else -> 1.08f }
                line = h.groupValues[2]
            } else if (Regex("^\\s*[-*+]\\s+.*").matches(line)) {
                line = "•  " + line.replaceFirst(Regex("^\\s*[-*+]\\s+"), "")
            }
            val start = sb.length
            appendInline(sb, line)
            if (headingScale > 0f) {
                sb.setSpan(StyleSpan(Typeface.BOLD), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                sb.setSpan(RelativeSizeSpan(headingScale), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
            if (index < lines.size - 1) sb.append('\n')
        }
        return TextView(context).apply {
            setText(sb)
            setTextColor(color)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setLineSpacing(3 * dp, 1f)
            setTextIsSelectable(true)
            movementMethod = LinkMovementMethod.getInstance()
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = (2 * dp).toInt(); bottomMargin = (2 * dp).toInt() }
        }
    }

    /** **bold**, *italic* / _italic_ and `code` inside one line. */
    private fun appendInline(sb: SpannableStringBuilder, line: String) {
        val pattern = Regex("(\\*\\*(.+?)\\*\\*)|(`([^`]+)`)|((?<![\\w*])\\*([^*\\s][^*]*?)\\*(?![\\w*]))")
        var last = 0
        for (m in pattern.findAll(line)) {
            sb.append(line.substring(last, m.range.first))
            val start = sb.length
            when {
                m.groups[2] != null -> {
                    sb.append(m.groupValues[2])
                    sb.setSpan(StyleSpan(Typeface.BOLD), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                m.groups[4] != null -> {
                    sb.append(m.groupValues[4])
                    sb.setSpan(TypefaceSpan("monospace"), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    sb.setSpan(BackgroundColorSpan(0x33808080), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                else -> {
                    sb.append(m.groupValues[6])
                    sb.setSpan(StyleSpan(Typeface.ITALIC), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
            last = m.range.last + 1
        }
        sb.append(line.substring(last))
    }

    private fun codeBlock(context: Context, lang: String, code: String, dp: Float): LinearLayout {
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply { setColor(0xFF14161C.toInt()); cornerRadius = 12 * dp }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = (8 * dp).toInt(); bottomMargin = (8 * dp).toInt() }
        }
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding((12 * dp).toInt(), (6 * dp).toInt(), (12 * dp).toInt(), (6 * dp).toInt())
            background = GradientDrawable().apply {
                setColor(0xFF22252E.toInt())
                cornerRadii = floatArrayOf(12 * dp, 12 * dp, 12 * dp, 12 * dp, 0f, 0f, 0f, 0f)
            }
        }
        header.addView(TextView(context).apply {
            text = lang.ifBlank { "code" }
            setTextColor(0xFF9AA0AE.toInt()); setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        header.addView(TextView(context).apply {
            text = "Copy"
            setTextColor(0xFF4DA3FF.toInt()); setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
            setPadding((8 * dp).toInt(), (4 * dp).toInt(), 0, (4 * dp).toInt())
            setOnClickListener {
                val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText("code", code))
                Toast.makeText(context, "Code copied", Toast.LENGTH_SHORT).show()
            }
        })
        box.addView(header)
        val scroll = HorizontalScrollView(context).apply { isHorizontalScrollBarEnabled = false }
        scroll.addView(TextView(context).apply {
            text = highlight(code)
            typeface = Typeface.MONOSPACE
            setTextColor(0xFFE6E8EE.toInt())
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTextIsSelectable(true)
            setPadding((12 * dp).toInt(), (10 * dp).toInt(), (12 * dp).toInt(), (12 * dp).toInt())
        })
        box.addView(scroll)
        return box
    }

    private val KEYWORDS = Regex(
        "\\b(fun|val|var|class|object|interface|def|import|from|return|if|else|elif|for|while|when|try|catch|except|finally|" +
            "function|const|let|public|private|static|void|int|string|boolean|new|null|None|True|False|true|false|in|is|not|and|or|" +
            "async|await|package|override|data|struct|enum|switch|case|break|continue|throw|raise|with|as|lambda|yield|include|using|namespace)\\b"
    )
    private val STRINGS = Regex("\"(?:[^\"\\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\\n]|\\\\.)*'")
    private val COMMENTS = Regex("(//[^\\n]*|#[^\\n]*)")
    private val NUMBERS = Regex("\\b\\d+(?:\\.\\d+)?\\b")

    /** Light, language-agnostic colouring (keywords, strings, comments, numbers). */
    private fun highlight(code: String): SpannableStringBuilder {
        val sb = SpannableStringBuilder(code)
        fun paint(r: Regex, color: Int) {
            for (m in r.findAll(code)) sb.setSpan(ForegroundColorSpan(color), m.range.first, m.range.last + 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        paint(NUMBERS, Color.parseColor("#F2A365"))
        paint(KEYWORDS, Color.parseColor("#C792EA"))
        paint(STRINGS, Color.parseColor("#9ECE6A"))
        paint(COMMENTS, Color.parseColor("#6B7280"))
        return sb
    }
}
