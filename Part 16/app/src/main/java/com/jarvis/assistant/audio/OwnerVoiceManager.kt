package com.jarvis.assistant.audio

import android.util.Log
import com.jarvis.assistant.data.preferences.AppPreferences
import org.json.JSONObject
import org.vosk.Recognizer
import kotlin.math.sqrt

data class VoiceMatchResult(
    val isMatch: Boolean,
    val distance: Float,
    val similarityPercent: Int,
    val threshold: Float,
    val hasExtractedVector: Boolean = true
)

object OwnerVoiceManager {
    private const val TAG = "OwnerVoiceManager"

    // Vosk/Kaldi 128-d x-vector cosine distance thresholds.
    // For identical speaker across mobile recordings with varying distance/pitch,
    // cosine distance (1.0 - cosSim) ranges between 0.40 and 0.68.
    // Completely different speakers typically measure 0.85 to 1.30+.
    // Part 12: thresholds are 0.08 tighter than Part 11, and the match now also needs the averaged profile,
    // a consistent second half of long audio, and a clean "speech, not music" verdict (SpeechGate).
    const val DEFAULT_THRESHOLD = 0.62f   // Balanced
    const val STRICT_THRESHOLD = 0.54f    // Strict: high security
    const val RELAXED_THRESHOLD = 0.70f   // Relaxed: tolerant of noisy environments

    /**
     * Calculates the cosine distance between two speaker embedding vectors:
     * distance = 1.0 - (dot(v1, v2) / (norm(v1) * norm(v2)))
     * Range is [0.0, 2.0]. Lower values indicate identical vocal characteristics.
     */
    fun calculateCosineDistance(v1: FloatArray, v2: FloatArray): Float {
        if (v1.isEmpty() || v2.isEmpty() || v1.size != v2.size) return 1.0f

        var dot = 0.0
        var norm1 = 0.0
        var norm2 = 0.0

        for (i in v1.indices) {
            val a = v1[i].toDouble()
            val b = v2[i].toDouble()
            dot += a * b
            norm1 += a * a
            norm2 += b * b
        }

        if (norm1 <= 0.0 || norm2 <= 0.0) return 1.0f

        val cosSim = (dot / (sqrt(norm1) * sqrt(norm2))).coerceIn(-1.0, 1.0)
        return (1.0 - cosSim).toFloat().coerceIn(0.0f, 2.0f)
    }

    /**
     * Converts a cosine distance to a human-friendly similarity percentage [0..100].
     */
    fun distanceToSimilarityPercent(distance: Float): Int {
        val sim = (1.0f - (distance / 1.35f)) * 100f
        return sim.toInt().coerceIn(0, 100)
    }

    /**
     * Computes the centroid (normalized average) of multiple speaker sample embeddings.
     */
    fun averageVectors(vectors: List<FloatArray>): FloatArray? {
        if (vectors.isEmpty()) return null
        val dim = vectors[0].size
        val avg = FloatArray(dim)

        for (vec in vectors) {
            if (vec.size != dim) continue
            for (i in 0 until dim) {
                avg[i] += vec[i]
            }
        }

        val count = vectors.size.toFloat()
        for (i in 0 until dim) {
            avg[i] /= count
        }

        // Normalize the averaged vector
        var norm = 0.0
        for (v in avg) {
            norm += v.toDouble() * v.toDouble()
        }
        val sqrtNorm = sqrt(norm).toFloat()
        if (sqrtNorm > 0f) {
            for (i in 0 until dim) {
                avg[i] /= sqrtNorm
            }
        }

        return avg
    }

    /**
     * Extracts a speaker embedding vector (x-vector) from a 16kHz mono 16-bit PCM audio buffer.
     */
    @Synchronized
    fun extractSpeakerVector(pcmAudio: ByteArray): FloatArray? {
        val model = VoskModelManager.model
        val spkModel = VoskModelManager.speakerModel

        if (model == null || spkModel == null) {
            Log.w(TAG, "Cannot extract speaker vector: Vosk model or speaker model is not ready")
            return null
        }
        if (pcmAudio.size < 3200) { // Require at least 100ms of audio (16000 * 2 * 0.1)
            Log.w(TAG, "Audio buffer too short for speaker extraction (${pcmAudio.size} bytes)")
            return null
        }

        var rec: Recognizer? = null
        return try {
            rec = Recognizer(model, 16000.0f, spkModel)

            // Feed audio in clean 4096-byte blocks so Kaldi's acoustic and x-vector pipeline processes all frames
            var offset = 0
            val chunkSize = 4096
            while (offset < pcmAudio.size) {
                val len = minOf(chunkSize, pcmAudio.size - offset)
                rec.acceptWaveForm(pcmAudio.copyOfRange(offset, offset + len), len)
                offset += len
            }

            // Feed 400ms of trailing silence padding so Kaldi's nnet3 context window completes pooling on short commands
            val silencePadding = ByteArray(12800)
            rec.acceptWaveForm(silencePadding, silencePadding.size)

            val jsonStr = rec.finalResult
            if (jsonStr.isNullOrBlank()) return null

            val json = JSONObject(jsonStr)
            if (json.has("spk")) {
                val arr = json.getJSONArray("spk")
                val vector = FloatArray(arr.length()) { i -> arr.getDouble(i).toFloat() }
                if (vector.isNotEmpty()) vector else null
            } else {
                Log.d(TAG, "No 'spk' field found in Vosk final result: $jsonStr")
                null
            }
        } catch (e: Throwable) {
            Log.e(TAG, "Error extracting speaker vector from PCM: ${e.message}", e)
            null
        } finally {
            try {
                rec?.close()
            } catch (_: Exception) {}
        }
    }

    /**
     * Verifies an extracted speaker vector against the enrolled owner profile stored in preferences.
     * Uses multi-sample nearest-neighbor + centroid matching:
     * Compares against both the averaged centroid AND each individual enrolled sample vector.
     */
    fun verifySpeakerVector(currentVector: FloatArray, prefs: AppPreferences): VoiceMatchResult {
        val threshold = prefs.ownerVoiceThreshold
        val owners = ArrayList<Pair<FloatArray?, List<FloatArray>>>()
        owners.add(prefs.getOwnerVoiceProfile() to prefs.getOwnerVoiceSamples())
        try {
            for (o in OwnerVoices.extras(com.jarvis.assistant.JarvisApp.instance)) owners.add(o.master to o.samples)   // Part 16: owners 2 and 3
        } catch (e: Exception) { }
        val enrolled = owners.filter { (m, s) -> (m != null && m.isNotEmpty()) || s.isNotEmpty() }
        if (enrolled.isEmpty()) {
            // No profile enrolled yet; allow all speakers by default
            return VoiceMatchResult(isMatch = true, distance = 0.0f, similarityPercent = 100, threshold = threshold)
        }
        var best: VoiceMatchResult? = null
        for ((masterProfile, sampleProfiles) in enrolled) {
            var minDistance = 2.0f
            if (masterProfile != null && masterProfile.isNotEmpty()) {
                val d = calculateCosineDistance(currentVector, masterProfile)
                if (d < minDistance) minDistance = d
            }
            for (sample in sampleProfiles) {
                val d = calculateCosineDistance(currentVector, sample)
                if (d < minDistance) minDistance = d
            }
            // the nearest sample alone is not enough: the averaged profile of that owner must be close too
            val centroidOk = masterProfile == null || masterProfile.isEmpty() ||
                calculateCosineDistance(currentVector, masterProfile) <= threshold + 0.06f
            val r = VoiceMatchResult(isMatch = minDistance <= threshold && centroidOk, distance = minDistance,
                similarityPercent = distanceToSimilarityPercent(minDistance), threshold = threshold)
            val cur = best
            if (cur == null || (r.isMatch && !cur.isMatch) || (r.isMatch == cur.isMatch && r.distance < cur.distance)) best = r
        }
        return best!!
    }

    /**
     * Verifies raw PCM audio against the enrolled owner profile.
     */
    fun verifySpeakerAudio(pcmAudio: ByteArray, prefs: AppPreferences): VoiceMatchResult {
        if (!prefs.isOwnerVoiceEnabled || (!prefs.hasOwnerVoiceProfile() && OwnerVoices.extras(com.jarvis.assistant.JarvisApp.instance).isEmpty())) {
            return VoiceMatchResult(
                isMatch = true,
                distance = 0.0f,
                similarityPercent = 100,
                threshold = prefs.ownerVoiceThreshold
            )
        }

        // Songs, music and steady noise are never the owner talking to the phone.
        val gate = SpeechGate.check(pcmAudio)
        if (!gate.ok) {
            Log.w(TAG, "Voice rejected before matching: " + gate.reason)
            return VoiceMatchResult(false, 1.3f, 0, prefs.ownerVoiceThreshold, hasExtractedVector = false)
        }

        val vector = extractSpeakerVector(pcmAudio)
        if (vector == null) {
            Log.w(TAG, "Could not extract speaker vector from audio; insufficient voiced frames")
            return VoiceMatchResult(
                isMatch = false,
                distance = 1.0f,
                similarityPercent = 0,
                threshold = prefs.ownerVoiceThreshold,
                hasExtractedVector = false
            )
        }

        val first = verifySpeakerVector(vector, prefs)
        if (!first.isMatch) return first

        // Long audio: both halves must sound like the owner (blocks a stranger talking over / after the owner).
        if (pcmAudio.size >= 4 * 16000 * 2) {
            val mid = (pcmAudio.size / 2) and 1.inv()
            for (part in listOf(pcmAudio.copyOfRange(0, mid), pcmAudio.copyOfRange(mid, pcmAudio.size))) {
                val v = extractSpeakerVector(part) ?: continue
                val r = verifySpeakerVector(v, prefs)
                if (r.distance > prefs.ownerVoiceThreshold + 0.08f) {
                    return VoiceMatchResult(false, r.distance, r.similarityPercent, prefs.ownerVoiceThreshold)
                }
            }
        }
        return first
    }
}
