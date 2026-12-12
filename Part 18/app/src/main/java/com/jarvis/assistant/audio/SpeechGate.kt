package com.jarvis.assistant.audio

import kotlin.math.abs
import kotlin.math.sqrt

/**
 * Part 12 owner-voice pre-check. Before the speaker x-vector is compared, this gate rejects audio that is
 * clearly NOT a person talking to the phone: songs / music (sustained, steady pitch and no pauses) and
 * continuous noise. It only rejects on strong evidence so the owner is not locked out.
 * Input: 16 kHz mono 16-bit little-endian PCM.
 */
object SpeechGate {

    class Verdict(val ok: Boolean, val reason: String)

    private const val RATE = 16000

    fun check(pcm: ByteArray): Verdict {
        val n = pcm.size / 2
        val frame = RATE / 50   // 20 ms
        if (n < frame * 40) return Verdict(true, "short")      // < 0.8 s: nothing reliable to judge
        val s = ShortArray(n) { i -> ((pcm[2 * i + 1].toInt() shl 8) or (pcm[2 * i].toInt() and 0xFF)).toShort() }
        val frames = n / frame
        val rms = DoubleArray(frames)
        for (f in 0 until frames) {
            var e = 0.0
            for (k in 0 until frame) { val v = s[f * frame + k].toDouble(); e += v * v }
            rms[f] = sqrt(e / frame)
        }
        val sorted = rms.sorted()
        val peak = sorted[(frames * 0.95).toInt().coerceAtMost(frames - 1)]
        if (peak < 200.0) return Verdict(true, "quiet")

        // 1) Pauses: real speech breathes. Music and noise rarely drop below 12 % of the loud level for long.
        val quietLimit = peak * 0.12
        var longestRun = 0
        var run = 0
        var quietFrames = 0
        for (r in rms) {
            if (r < quietLimit) { quietFrames++; run++; longestRun = maxOf(longestRun, run) } else run = 0
        }
        val noPauses = quietFrames < frames * 0.04 && longestRun < 4

        // 2) Steady pitch: singing and instruments hold one note for a long time, speech glides.
        val minLag = RATE / 450
        val maxLag = RATE / 70
        val win = frame * 2
        var steadyRun = 0
        var longestSteady = 0
        var lastHz = 0.0
        var f = 0
        while ((f + 2) * frame <= n) {
            if (rms[f] > peak * 0.25) {
                val hz = pitch(s, f * frame, win, minLag, maxLag)
                if (hz > 0 && lastHz > 0 && abs(hz - lastHz) / lastHz < 0.025) {
                    steadyRun++
                } else steadyRun = 0
                longestSteady = maxOf(longestSteady, steadyRun)
                lastHz = hz
            } else { steadyRun = 0; lastHz = 0.0 }
            f += 2
        }
        val sustainedNote = longestSteady >= 15       // about 0.6 s on one steady note (every second frame is measured)

        return when {
            noPauses && sustainedNote -> Verdict(false, "music or singing")
            sustainedNote && longestSteady >= 28 -> Verdict(false, "sustained note (music)")
            noPauses && frames > 150 -> Verdict(false, "continuous sound without pauses")
            else -> Verdict(true, "speech")
        }
    }

    private fun pitch(s: ShortArray, start: Int, win: Int, minLag: Int, maxLag: Int): Double {
        var zero = 0.0
        for (k in 0 until win) zero += s[start + k].toDouble() * s[start + k]
        if (zero <= 0.0) return 0.0
        var best = 0.0
        var bestLag = 0
        for (lag in minLag..maxLag) {
            var acc = 0.0
            var k = 0
            while (k + lag < win) { acc += s[start + k].toDouble() * s[start + k + lag]; k += 2 }
            if (acc > best) { best = acc; bestLag = lag }
        }
        return if (bestLag > 0 && best * 2 / zero > 0.5) RATE.toDouble() / bestLag else 0.0
    }
}
