package com.jarvis.assistant.ui.part12

import android.app.Activity
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.jarvis.assistant.R
import com.jarvis.assistant.util.ThemeManager

/** Tiny helpers so the Part 12 screens match the app theme without extra XML files. */
object UiKit {

    fun dp(ctx: Context, v: Int): Int = (v * ctx.resources.displayMetrics.density + 0.5f).toInt()

    fun attr(ctx: Context, attr: Int, fallback: Int = Color.WHITE): Int {
        val tv = TypedValue()
        return if (ctx.theme.resolveAttribute(attr, tv, true)) tv.data else fallback
    }

    fun primary(ctx: Context) = attr(ctx, R.attr.themeTextPrimary)
    fun muted(ctx: Context) = attr(ctx, R.attr.themeTextMuted, Color.GRAY)

    /** Themed full-screen scrolling page with a back button + title. Returns the content column. */
    fun page(activity: Activity, title: String): LinearLayout {
        val ctx: Context = activity
        val root = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val top = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(ctx, 12), dp(ctx, 30), dp(ctx, 12), dp(ctx, 8))
        }
        val back = TextView(ctx).apply {
            text = "‹"; textSize = 30f; setTextColor(primary(ctx))
            setPadding(dp(ctx, 12), 0, dp(ctx, 16), 0)
            setOnClickListener { activity.finish() }
        }
        top.addView(back)
        top.addView(TextView(ctx).apply {
            text = title; textSize = 20f; setTextColor(primary(ctx)); typeface = Typeface.DEFAULT_BOLD
        })
        root.addView(top)
        val scroll = ScrollView(ctx)
        val col = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 16), dp(ctx, 4), dp(ctx, 16), dp(ctx, 40))
        }
        scroll.addView(col)
        root.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        activity.setContentView(root)
        ThemeManager.applyDynamicBackground(root)
        return col
    }

    fun card(ctx: Context): LinearLayout = LinearLayout(ctx).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(R.drawable.bg_jarvis_card)
        setPadding(dp(ctx, 16), dp(ctx, 14), dp(ctx, 16), dp(ctx, 14))
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            .apply { bottomMargin = dp(ctx, 12) }
    }

    fun label(ctx: Context, text: String, size: Float = 14f, bold: Boolean = false, muted: Boolean = false): TextView =
        TextView(ctx).apply {
            this.text = text; textSize = size
            setTextColor(if (muted) muted(ctx) else primary(ctx))
            if (bold) typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(ctx, 4), 0, dp(ctx, 4))
        }

    fun input(ctx: Context, hint: String, value: String = "", secret: Boolean = false): EditText =
        EditText(ctx).apply {
            this.hint = hint; setText(value); textSize = 14f
            setTextColor(primary(ctx)); setHintTextColor(muted(ctx))
            setSingleLine(true)
            if (secret) {
                inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
            }
        }

    fun button(ctx: Context, text: String, onClick: () -> Unit): Button =
        Button(ctx).apply {
            this.text = text; isAllCaps = false; setTextColor(Color.WHITE)
            setBackgroundResource(R.drawable.bg_jarvis_pill_button)
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, 46))
                .apply { topMargin = dp(ctx, 8) }
            setOnClickListener { onClick() }
        }

    fun chip(ctx: Context, text: String, selected: Boolean, onClick: () -> Unit): TextView =
        TextView(ctx).apply {
            this.text = text; textSize = 13f
            setTextColor(if (selected) Color.WHITE else primary(ctx))
            setBackgroundResource(if (selected) R.drawable.bg_jarvis_pill_button else R.drawable.bg_jarvis_chip)
            setPadding(dp(ctx, 14), dp(ctx, 8), dp(ctx, 14), dp(ctx, 8))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { rightMargin = dp(ctx, 8); bottomMargin = dp(ctx, 8) }
            setOnClickListener { onClick() }
        }


    fun gone(v: View) { v.visibility = View.GONE }
}
