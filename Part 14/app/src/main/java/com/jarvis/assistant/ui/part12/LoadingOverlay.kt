package com.jarvis.assistant.ui.part12

import android.app.Activity
import android.graphics.Typeface
import android.view.Gravity
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import com.jarvis.assistant.util.ThemeManager

/** Part 12 loading screen: same theme/background as the app, shows what Jarvis can do, fades out by itself. */
object LoadingOverlay {

    private var shownThisProcess = false

    fun show(activity: Activity, holdMs: Long = 1100L) {
        if (shownThisProcess) return
        shownThisProcess = true
        val ctx = activity
        val root = activity.findViewById<ViewGroup>(android.R.id.content)
        val overlay = FrameLayout(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            isClickable = true
            elevation = 100f
        }
        ThemeManager.applyDynamicBackground(overlay)
        val col = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
        }
        col.addView(TextView(ctx).apply {
            text = "JARVIS"; textSize = 34f; typeface = Typeface.DEFAULT_BOLD
            letterSpacing = 0.25f; setTextColor(UiKit.primary(ctx)); gravity = Gravity.CENTER
        })
        col.addView(TextView(ctx).apply {
            text = "Voice  ·  Chat  ·  Math  ·  Markets  ·  PC Control"
            textSize = 12f; setTextColor(UiKit.muted(ctx)); gravity = Gravity.CENTER
            setPadding(0, UiKit.dp(ctx, 8), 0, UiKit.dp(ctx, 28))
        })
        col.addView(ProgressBar(ctx).apply { isIndeterminate = true })
        col.addView(TextView(ctx).apply {
            text = "Getting everything ready ..."; textSize = 12f
            setTextColor(UiKit.muted(ctx)); gravity = Gravity.CENTER
            setPadding(0, UiKit.dp(ctx, 14), 0, 0)
        })
        overlay.addView(col, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        root.addView(overlay)
        overlay.postDelayed({
            overlay.animate().alpha(0f).setDuration(350).withEndAction { root.removeView(overlay) }.start()
        }, holdMs)
    }
}
