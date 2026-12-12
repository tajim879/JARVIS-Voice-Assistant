package com.jarvis.assistant.ui.part12

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.graphics.Typeface
import android.view.Gravity
import android.view.View
import android.view.animation.OvershootInterpolator
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.jarvis.assistant.R
import com.jarvis.assistant.audio.OwnerVoiceManager
import com.jarvis.assistant.audio.OwnerVoices
import com.jarvis.assistant.audio.SpeechGate
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.withContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * "Voice Match" for up to 3 owners (used by the welcome pages and by Settings > Owner voices).
 * A phrase is shown; you say it; its words light up while you speak; when you finish, the next phrase comes.
 * After the last phrase your voice profile is built. Jarvis then answers only these voices.
 */
class OwnerVoiceStep(
    private val activity: AppCompatActivity,
    private val askMic: () -> Unit,
    private val onChange: () -> Unit
) {
    private val allPhrases = listOf(
        "Hey Jarvis",
        "Hey Jarvis, what's the weather today",
        "Hey Jarvis, play some music",
        "Hey Jarvis, set an alarm for seven",
        "Hey Jarvis, call my friend"
    )
    /** Weak phones get a shorter setup (3 phrases) and a shorter long-sample analysis. */
    private val lowEnd: Boolean by lazy {
        val am = activity.getSystemService(android.content.Context.ACTIVITY_SERVICE) as android.app.ActivityManager
        am.isLowRamDevice || am.memoryClass < 160 || Runtime.getRuntime().availableProcessors() <= 4
    }
    private val phrases: List<String> get() = if (lowEnd) allPhrases.take(3) else allPhrases
    private var selected = 1
    private var job: Job? = null
    private lateinit var root: LinearLayout
    private val accent get() = UiKit.attr(activity, R.attr.themeAccent, Color.parseColor("#4DA3FF"))

    private fun micOk() = ContextCompat.checkSelfPermission(activity, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    fun build(): LinearLayout {
        root = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        render()
        return root
    }

    private fun render() {
        root.removeAllViews()
        val chips = LinearLayout(activity)
        for (slot in 1..OwnerVoices.MAX) {
            val has = OwnerVoices.enrolled(activity, slot)
            chips.addView(UiKit.chip(activity, (if (has) "\u2705 " else "") + "Owner $slot", slot == selected) { job?.cancel(); selected = slot; render() })
        }
        root.addView(chips)
        val card = UiKit.card(activity)
        root.addView(card)
        val slot = selected
        val has = OwnerVoices.enrolled(activity, slot)
        card.addView(UiKit.label(activity, "Owner $slot" + if (slot == 1) " (you)" else " (optional)", 17f, bold = true))
        val name: EditText = UiKit.input(activity, "Name", if (has) OwnerVoices.name(activity, slot) else "")
        card.addView(name)
        card.addView(UiKit.label(activity, if (has) "Voice saved. Jarvis will answer this voice." else "Say " + phrases.size + " short phrases. The words light up as you speak.", 12f, muted = true))
        card.addView(UiKit.button(activity, if (has) "Record again" else "Start voice setup") {
            if (!micOk()) { askMic(); return@button }
            session(slot, name.text.toString().ifBlank { "Owner $slot" })
        })
        if (has) card.addView(UiKit.chip(activity, "Remove this owner", false) { OwnerVoices.delete(activity, slot); onChange() })
    }

    // ------------------------------------------------------------------ one setup session (5 phrases)
    private fun session(slot: Int, ownerName: String) {
        root.removeAllViews()
        val card = UiKit.card(activity)
        root.addView(card)
        card.addView(UiKit.label(activity, "Owner $slot: say each phrase out loud", 14f, muted = true).also { it.gravity = Gravity.CENTER })

        val dots = LinearLayout(activity).apply { gravity = Gravity.CENTER }
        card.addView(dots)

        val orb = View(activity).apply {
            background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(Color.WHITE, accent, Color.parseColor("#102040"))).also { it.shape = GradientDrawable.OVAL }
        }
        card.addView(orb, LinearLayout.LayoutParams(UiKit.dp(activity, 72), UiKit.dp(activity, 72)).apply { gravity = Gravity.CENTER_HORIZONTAL; topMargin = UiKit.dp(activity, 14); bottomMargin = UiKit.dp(activity, 14) })

        val phraseView = TextView(activity).apply { textSize = 25f; gravity = Gravity.CENTER; setLineSpacing(0f, 1.15f) }
        card.addView(phraseView, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, UiKit.dp(activity, 110)))
        val hint = UiKit.label(activity, "", 12f, muted = true).also { it.gravity = Gravity.CENTER }
        card.addView(hint)
        card.addView(UiKit.chip(activity, "Cancel", false) { job?.cancel(); render() })

        fun drawDots(done: Int) {
            dots.removeAllViews()
            for (i in phrases.indices) {
                val d = View(activity)
                d.background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(if (i < done) accent else Color.TRANSPARENT)
                    setStroke(UiKit.dp(activity, 2), if (i <= done) accent else UiKit.muted(activity))
                }
                dots.addView(d, LinearLayout.LayoutParams(UiKit.dp(activity, 12), UiKit.dp(activity, 12)).apply { marginStart = UiKit.dp(activity, 5); marginEnd = UiKit.dp(activity, 5) })
            }
        }

        fun showPhrase(text: String, lit: Int) {
            val words = text.split(" ")
            val sb = SpannableStringBuilder()
            words.forEachIndexed { i, w ->
                val s = sb.length
                sb.append(w)
                val on = i < lit
                sb.setSpan(ForegroundColorSpan(if (on) accent else UiKit.muted(activity)), s, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                if (on) sb.setSpan(StyleSpan(Typeface.BOLD), s, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                if (i < words.size - 1) sb.append(" ")
            }
            phraseView.text = sb
        }

        job?.cancel()
        job = activity.lifecycleScope.launch {
            val recorder = VoiceMatchRecorder()
            val vectors = ArrayList<FloatArray>()
            val all = java.io.ByteArrayOutputStream()
            var i = 0
            var tries = 0
            while (i < phrases.size) {
                val phrase = phrases[i]
                val words = phrase.split(" ")
                drawDots(i)
                // the new phrase flies in
                phraseView.alpha = 0f; phraseView.translationY = UiKit.dp(activity, 24).toFloat()
                showPhrase(phrase, 0)
                phraseView.animate().alpha(1f).translationY(0f).setDuration(380).setInterpolator(OvershootInterpolator(0.8f)).start()
                hint.text = "Say it now ..."
                val expected = 0.5 + words.sumOf { 0.11 + 0.07 * it.trim(',', '.', '\'').length }
                var lastLit = 0
                val r = recorder.listen(expected,
                    onLevel = { lv -> val sc = 1f + lv * 0.7f; orb.scaleX = sc; orb.scaleY = sc },
                    onProgress = { p -> val lit = (p * words.size + 0.5f).toInt().coerceIn(0, words.size); if (lit != lastLit) { lastLit = lit; showPhrase(phrase, lit) } })
                orb.scaleX = 1f; orb.scaleY = 1f
                val pcm = r.pcm
                if (pcm == null) {
                    tries++
                    hint.text = r.error ?: "Try again."
                    if (tries >= 4) { hint.text = (r.error ?: "") + " Tap Cancel and try again in a quieter place."; return@launch }
                    delay(1500); continue
                }
                hint.text = "Checking ..."
                val gate = withContext(Dispatchers.Default) { SpeechGate.check(pcm) }
                if (!gate.ok) { hint.text = "That sounded like " + gate.reason + ". Please speak the phrase."; tries++; delay(1600); if (tries >= 4) return@launch; continue }
                // phrase done: every word lights up, small pop
                showPhrase(phrase, words.size)
                hint.text = "\u2713 Got it"
                phraseView.animate().scaleX(1.08f).scaleY(1.08f).setDuration(140).withEndAction { phraseView.animate().scaleX(1f).scaleY(1f).setDuration(160).start() }.start()
                all.write(pcm)
                withContext(Dispatchers.Default) { OwnerVoiceManager.extractSpeakerVector(pcm) }?.let { vectors.add(it) }
                i++
                delay(750)
            }
            drawDots(phrases.size)
            hint.text = "Building your voice profile ..."
            phraseView.text = ""
            // the whole session as one longer sample is the most reliable one
            run {
                val limit = if (lowEnd) 256_000 else 320_000        // the last 8 s (weak phone) or 10 s of the whole session
                val whole = all.toByteArray().let { if (it.size > limit) it.copyOfRange(it.size - limit, it.size) else it }
                withContext(Dispatchers.Default) { OwnerVoiceManager.extractSpeakerVector(whole) }?.let { vectors.add(it) }
            }
            val master = withContext(Dispatchers.Default) { if (vectors.size >= 2) OwnerVoiceManager.averageVectors(vectors) else null }
            if (master == null) { hint.text = "I could not hear enough of your voice. Tap Cancel and try once more, a little closer to the phone."; return@launch }
            OwnerVoices.save(activity, slot, ownerName, master, vectors)
            hint.text = "\u2705 Voice saved"
            delay(900)
            onChange()
        }
    }
}
