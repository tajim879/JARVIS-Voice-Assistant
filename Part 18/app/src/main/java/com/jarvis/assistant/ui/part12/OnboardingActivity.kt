package com.jarvis.assistant.ui.part12

import android.animation.ObjectAnimator
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.animation.DecelerateInterpolator
import android.view.animation.OvershootInterpolator
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.assistant.ai.AiProvider
import com.jarvis.assistant.ai.AiSettings
import com.jarvis.assistant.data.model.GeminiConstants
import com.jarvis.assistant.util.ThemeManager

/**
 * First start: three cards fly in one after another, in the app's own theme:
 *   1. your name   2. the persona   3. the API key (skip is allowed, nothing nags you afterwards).
 */
class OnboardingActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_STEP = "step"
        private const val PREFS = "jarvis_onboarding"
        // Part 16: everybody sees the four welcome pages once (name, persona, API key, owner voices). None can be skipped.
        fun isDone(c: Context): Boolean = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("done16", false)
        private fun markDone(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("done16", true).apply()
    }

    private lateinit var stage: FrameLayout
    private lateinit var dots: LinearLayout
    private var step = 0
    private val mic = registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { }
    private var current: View? = null
    private var chosenPersona: String = GeminiConstants.PERSONALITY_ASSISTANT
    private var provider = AiProvider.GEMINI
    private val accent get() = UiKit.attr(this, R.attr.themeAccent, Color.parseColor("#4DA3FF"))

    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        val root = FrameLayout(this)
        ThemeManager.applyDynamicBackground(root)

        // pulsing orb
        val orb = View(this)
        val g = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(Color.WHITE, accent, Color.parseColor("#102040")))
        g.shape = GradientDrawable.OVAL; g.gradientType = GradientDrawable.RADIAL_GRADIENT; g.gradientRadius = UiKit.dp(this, 46).toFloat()
        orb.background = g
        root.addView(orb, FrameLayout.LayoutParams(UiKit.dp(this, 92), UiKit.dp(this, 92), Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply { topMargin = UiKit.dp(this@OnboardingActivity, 70) })
        for (prop in listOf(View.SCALE_X, View.SCALE_Y)) {
            ObjectAnimator.ofFloat(orb, prop, 0.9f, 1.12f).apply { duration = 1400; repeatCount = ObjectAnimator.INFINITE; repeatMode = ObjectAnimator.REVERSE; start() }
        }
        root.addView(TextView(this).apply {
            text = "JARVIS"; textSize = 22f; typeface = Typeface.DEFAULT_BOLD; letterSpacing = 0.3f; setTextColor(UiKit.primary(this@OnboardingActivity)); gravity = Gravity.CENTER
        }, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP).apply { topMargin = UiKit.dp(this@OnboardingActivity, 176) })

        dots = LinearLayout(this).apply { gravity = Gravity.CENTER }
        root.addView(dots, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM).apply { bottomMargin = UiKit.dp(this@OnboardingActivity, 28) })

        stage = FrameLayout(this)
        root.addView(stage, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT).apply {
            topMargin = UiKit.dp(this@OnboardingActivity, 230); bottomMargin = UiKit.dp(this@OnboardingActivity, 60)
        })
        setContentView(root)
        show(intent.getIntExtra(EXTRA_STEP, 0), forward = true)
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() { if (step > 0) show(step - 1, forward = false) }      // the first page can not be left

    // ------------------------------------------------------------------ steps
    private fun show(next: Int, forward: Boolean) {
        step = next
        refreshDots()
        val old = current
        val card = when (next) { 0 -> nameCard(); 1 -> personaCard(); 2 -> apiCard(); else -> ownerCard() }
        current = card
        val w = resources.displayMetrics.widthPixels.toFloat()
        old?.animate()?.translationX(if (forward) -w else w)?.alpha(0f)?.scaleX(0.85f)?.scaleY(0.85f)?.setDuration(320)
            ?.setInterpolator(DecelerateInterpolator())?.withEndAction { stage.removeView(old) }?.start()
        stage.addView(card, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        card.translationX = if (forward) w else -w; card.alpha = 0f; card.scaleX = 0.9f; card.scaleY = 0.9f
        card.animate().translationX(0f).alpha(1f).scaleX(1f).scaleY(1f).setDuration(520).setInterpolator(OvershootInterpolator(0.9f)).start()
        // children fly in one by one
        val box = (card as? ScrollView)?.getChildAt(0) as? LinearLayout
        box?.let { b ->
            for (i in 0 until b.childCount) {
                val v = b.getChildAt(i)
                v.translationY = UiKit.dp(this, 40).toFloat(); v.alpha = 0f
                v.animate().translationY(0f).alpha(1f).setStartDelay(140L + i * 90L).setDuration(420).setInterpolator(DecelerateInterpolator()).start()
            }
        }
    }

    private fun refreshDots() {
        dots.removeAllViews()
        for (i in 0..3) {
            val d = View(this)
            d.background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = UiKit.dp(this@OnboardingActivity, 4).toFloat()
                setColor(if (i == step) accent else UiKit.muted(this@OnboardingActivity))
            }
            dots.addView(d, LinearLayout.LayoutParams(UiKit.dp(this, if (i == step) 22 else 8), UiKit.dp(this, 8)).apply {
                marginStart = UiKit.dp(this@OnboardingActivity, 4); marginEnd = UiKit.dp(this@OnboardingActivity, 4)
            })
        }
    }

    private fun page(): Pair<ScrollView, LinearLayout> {
        val scroll = ScrollView(this).apply { isVerticalScrollBarEnabled = false }
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(UiKit.dp(this@OnboardingActivity, 22), 0, UiKit.dp(this@OnboardingActivity, 22), UiKit.dp(this@OnboardingActivity, 20)) }
        scroll.addView(col)
        return scroll to col
    }

    private fun heading(col: LinearLayout, title: String, sub: String) {
        col.addView(UiKit.label(this, title, 22f, bold = true))
        col.addView(UiKit.label(this, sub, 13f, muted = true))
    }

    private fun primaryButton(text: String, onClick: () -> Unit) = UiKit.button(this, text, onClick)

    private fun nameCard(): View {
        val (scroll, col) = page()
        heading(col, "Hello! What should I call you?", "I will use this name when I talk to you.")
        val box = UiKit.card(this)
        val input: EditText = UiKit.input(this, "Your name", JarvisApp.instance.preferences.userName.takeIf { it != "Tajim" && it.isNotBlank() } ?: "").apply { textSize = 20f }
        box.addView(input)
        col.addView(box)
        col.addView(primaryButton("Next") {
            val n = input.text.toString().trim()
            if (n.isEmpty()) { input.error = "Type a name"; return@primaryButton }
            JarvisApp.instance.preferences.userName = n
            show(1, true)
        })
        return scroll
    }

    private fun personaCard(): View {
        val (scroll, col) = page()
        heading(col, "Choose a persona", "How should I speak with you? You can make your own voice persona later in Settings.")
        val options = listOf(
            Triple(GeminiConstants.PERSONALITY_ASSISTANT, "Jarvis Pro", "Smart, witty, does things for you"),
            Triple(GeminiConstants.PERSONALITY_GIRLFRIEND, "Pari", "Warm, caring, affectionate"),
            Triple(GeminiConstants.PERSONALITY_BOYFRIEND, "Kabir", "Confident, supportive, caring"),
            Triple(GeminiConstants.PERSONALITY_PROFESSIONAL, "Professional", "Formal, precise, efficient"),
            Triple(GeminiConstants.PERSONALITY_FOCUS, "Focus", "Short answers, no small talk")
        )
        val cards = ArrayList<Pair<LinearLayout, String>>()
        fun paint() { for ((c, key) in cards) c.setBackgroundResource(if (key == chosenPersona) R.drawable.bg_jarvis_pill_button else R.drawable.bg_jarvis_card) }
        for ((key, name, desc) in options) {
            val c = UiKit.card(this)
            c.addView(UiKit.label(this, name, 17f, bold = true).also { it.setTextColor(UiKit.primary(this)) })
            c.addView(UiKit.label(this, desc, 12f, muted = true))
            c.setOnClickListener { chosenPersona = key; paint() }
            cards.add(c to key); col.addView(c)
        }
        paint()
        col.addView(primaryButton("Next") {
            val prefs = JarvisApp.instance.preferences
            prefs.personality = chosenPersona
            prefs.voice = when (chosenPersona) { GeminiConstants.PERSONALITY_GIRLFRIEND -> "Aoede"; GeminiConstants.PERSONALITY_BOYFRIEND -> "Fenrir"; else -> "Charon" }
            show(2, true)
        })
        return scroll
    }

    private fun apiCard(): View {
        val (scroll, col) = page()
        heading(col, "Connect an AI", "An API key is needed. Paste one from any provider; you can add more later in Settings > AI Providers.")
        val row1 = LinearLayout(this); val row2 = LinearLayout(this)
        val box = UiKit.card(this)
        val keyInput: EditText = UiKit.input(this, provider.keyHint, AiSettings.key(this, provider), secret = true)
        fun chips() {
            row1.removeAllViews(); row2.removeAllViews()
            AiProvider.values().forEachIndexed { i, p ->
                (if (i < 3) row1 else row2).addView(UiKit.chip(this, p.label.substringBefore(" ("), p == provider) { provider = p; keyInput.setText(AiSettings.key(this, p)); keyInput.hint = p.keyHint; chips() })
            }
        }
        chips()
        col.addView(row1); col.addView(row2)
        box.addView(keyInput)
        col.addView(box)
        col.addView(UiKit.label(this, "Live voice conversation runs on Gemini, so a Gemini key unlocks it. Chat and research work with any provider.", 11f, muted = true))
        val msg = UiKit.label(this, "", 12f, muted = true)
        col.addView(msg)
        var saved = false
        fun accept() {
            AiSettings.setKey(this, provider, keyInput.text.toString()); AiSettings.setActive(this, provider)
            saved = true; show(3, true)
        }
        col.addView(primaryButton("Check key and continue") {
            val raw = keyInput.text.toString()
            val k = AiSettings.cleanKey(raw)
            if (k.isEmpty()) { msg.text = "An API key is required."; return@primaryButton }
            if (!AiSettings.looksLikeKey(raw)) {
                msg.text = "That does not look like an API key (it has spaces or several lines). Clear the box and paste only the key."
                keyInput.setText("")
                return@primaryButton
            }
            AiSettings.setKey(this, provider, k)
            msg.text = "Checking the key ..."
            lifecycleScope.launch {
                val r = com.jarvis.assistant.ai.AiClient.test(this@OnboardingActivity, provider)
                if (r.ok) accept() else {
                    msg.text = "That key did not work: " + (r.error ?: "unknown error")
                    if (!saved) col.addView(UiKit.chip(this@OnboardingActivity, "Use it anyway", false) { accept() })
                }
            }
        })
        return scroll
    }

    private fun ownerCard(): View {
        val (scroll, col) = page()
        heading(col, "Voice Match", "Say each phrase out loud and watch the words light up. Up to 3 people can set up their voice. Jarvis answers only these voices. At least one is required.")
        val holder = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val msg = UiKit.label(this, "", 12f, muted = true)
        lateinit var rebuild: () -> Unit
        rebuild = {
            holder.removeAllViews()
            holder.addView(OwnerVoiceStep(this, { mic.launch(android.Manifest.permission.RECORD_AUDIO) }, { rebuild() }).build())
        }
        rebuild()
        col.addView(holder)
        col.addView(msg)
        col.addView(primaryButton("Finish") {
            if (com.jarvis.assistant.audio.OwnerVoices.count(this) < 1) { msg.text = "Record at least one owner voice to continue."; return@primaryButton }
            finishFlying()
        })
        return scroll
    }

    private fun finishFlying() {
        markDone(this)
        current?.animate()?.translationY(-resources.displayMetrics.heightPixels.toFloat())?.alpha(0f)?.setDuration(450)?.withEndAction { finish() }?.start()
            ?: finish()
    }
}
