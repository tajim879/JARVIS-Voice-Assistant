package com.jarvis.assistant.util

import android.app.Activity
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.appcompat.app.AlertDialog
import com.jarvis.assistant.ui.part12.UiKit
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.text.DateFormat
import java.util.Date

/** Part 13: every solved math problem is saved with its date and time (and a small picture when one was used). */
object MathHistory {
    private const val PREFS = "jarvis_math_history"
    private const val MAX = 60

    class Entry(val time: Long, val question: String, val answer: String, val thumb: String?)

    private fun p(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun list(c: Context): List<Entry> {
        val out = ArrayList<Entry>()
        try {
            val a = JSONArray(p(c).getString("list", "[]"))
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                out.add(Entry(o.optLong("t"), o.optString("q"), o.optString("a"), o.optString("i").ifBlank { null }))
            }
        } catch (e: Exception) { }
        return out
    }

    fun add(c: Context, question: String, answer: String, picture: Bitmap?) {
        var thumb: String? = null
        if (picture != null) {
            val k = 160f / maxOf(picture.width, picture.height)
            val small = Bitmap.createScaledBitmap(picture, (picture.width * k).toInt().coerceAtLeast(1), (picture.height * k).toInt().coerceAtLeast(1), true)
            val out = ByteArrayOutputStream(); small.compress(Bitmap.CompressFormat.JPEG, 70, out)
            thumb = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
        }
        val l = (listOf(Entry(System.currentTimeMillis(), question, answer.take(6000), thumb)) + list(c)).take(MAX)
        val a = JSONArray()
        l.forEach { a.put(JSONObject().put("t", it.time).put("q", it.question).put("a", it.answer).put("i", it.thumb ?: "")) }
        p(c).edit().putString("list", a.toString()).apply()
    }

    fun clear(c: Context) = p(c).edit().remove("list").apply()

    /** Shows the saved problems; [onUse] puts a question text back into the input box. */
    fun show(activity: Activity, onUse: (String) -> Unit) {
        val items = list(activity)
        val col = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(UiKit.dp(activity, 16), UiKit.dp(activity, 8), UiKit.dp(activity, 16), UiKit.dp(activity, 8)) }
        val fmt = DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT)
        if (items.isEmpty()) col.addView(UiKit.label(activity, "Nothing saved yet. Solved problems appear here with their date and time.", 13f, muted = true))
        var dialog: AlertDialog? = null
        for (e in items) {
            val card = UiKit.card(activity)
            card.addView(UiKit.label(activity, fmt.format(Date(e.time)), 11f, muted = true))
            if (e.thumb != null) {
                val bytes = Base64.decode(e.thumb, Base64.DEFAULT)
                card.addView(ImageView(activity).apply { setImageBitmap(BitmapFactory.decodeByteArray(bytes, 0, bytes.size)); adjustViewBounds = true; maxHeight = UiKit.dp(activity, 90) })
            }
            card.addView(UiKit.label(activity, e.question.ifBlank { "(picture)" }, 14f, bold = true))
            card.addView(UiKit.label(activity, e.answer.take(220) + if (e.answer.length > 220) " ..." else "", 12f, muted = true))
            card.setOnClickListener {
                AlertDialog.Builder(activity).setTitle(fmt.format(Date(e.time))).setMessage(e.question + "\n\n" + e.answer)
                    .setPositiveButton("Use this question") { _, _ -> onUse(e.question); dialog?.dismiss() }
                    .setNegativeButton("Close", null).show()
            }
            col.addView(card)
        }
        val scroll = ScrollView(activity).apply { addView(col) }
        val b = AlertDialog.Builder(activity).setTitle("Math history").setView(scroll).setPositiveButton("Close", null)
        if (items.isNotEmpty()) b.setNeutralButton("Clear all") { _, _ -> clear(activity) }
        dialog = b.show()
    }
}
