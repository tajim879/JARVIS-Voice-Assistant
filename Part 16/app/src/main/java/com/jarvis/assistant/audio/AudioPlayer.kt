package com.jarvis.assistant.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.util.Log
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class AudioPlayer(
    private val onPlaybackStateChanged: (isPlaying: Boolean) -> Unit,
    private val onPlaybackAmplitude: (amplitude: Float) -> Unit
) {
    companion object {
        private const val TAG = "AudioPlayer"
        const val SAMPLE_RATE = 24000
        const val CHANNEL_CONFIG = AudioFormat.CHANNEL_OUT_MONO
        const val AUDIO_FORMAT = AudioFormat.ENCODING_PCM_16BIT
    }

    private var audioTrack: AudioTrack? = null
    private val trackLock = Any()
    private val audioQueue = LinkedBlockingQueue<ByteArray>()
    private val isRunning = AtomicBoolean(false)
    private val isPlayingState = AtomicBoolean(false)
    private var playbackThread: Thread? = null

    // ---- Part 13: make the spoken voice follow a recorded persona (pitch + speed) ----
    @Volatile private var targetPitchHz = 0f
    @Volatile private var targetSpeed = 1f
    private val pitchHistory = ArrayList<Float>()
    private var appliedPitch = 1f
    private var appliedSpeed = 1f

    private fun loadVoiceTarget() {
        try {
            val app = com.jarvis.assistant.JarvisApp.instance
            val persona = com.jarvis.assistant.data.CustomPersonas.find(app, app.preferences.personality) ?: return
            if (persona.pitchHz in 60..450) targetPitchHz = persona.pitchHz.toFloat()
            targetSpeed = when (persona.pace) { "slow" -> 0.92f; "fast" -> 1.1f; else -> 1f }
        } catch (e: Exception) { /* keep defaults */ }
    }

    /** Measures the pitch of Gemini's own voice on the fly and shifts it towards the recorded person's pitch. */
    private fun tuneVoice(chunk: ByteArray) {
        if (targetPitchHz <= 0f) return
        val n = chunk.size / 2
        if (n < 900) return
        val start = (n - 900) / 2
        val s = ShortArray(900) { i -> ((chunk[2 * (start + i) + 1].toInt() shl 8) or (chunk[2 * (start + i)].toInt() and 0xFF)).toShort() }
        var zero = 0.0
        for (v in s) zero += v.toDouble() * v
        if (zero / 900 < 250000.0) return                 // too quiet to measure
        val minLag = SAMPLE_RATE / 400
        val maxLag = SAMPLE_RATE / 70
        var best = 0.0
        var bestLag = 0
        for (lag in minLag..maxLag) {
            var acc = 0.0
            var k = 0
            while (k + lag < 900) { acc += s[k].toDouble() * s[k + lag]; k++ }
            if (acc > best) { best = acc; bestLag = lag }
        }
        if (bestLag == 0 || best / zero < 0.55) return
        pitchHistory.add(SAMPLE_RATE.toFloat() / bestLag)
        if (pitchHistory.size > 40) pitchHistory.removeAt(0)
        if (pitchHistory.size < 8) return
        val base = pitchHistory.sorted()[pitchHistory.size / 2]
        val desired = (targetPitchHz / base).coerceIn(0.7f, 1.45f)
        val next = appliedPitch * 0.85f + desired * 0.15f
        if (kotlin.math.abs(next - appliedPitch) < 0.02f && kotlin.math.abs(targetSpeed - appliedSpeed) < 0.001f) return
        appliedPitch = next
        appliedSpeed = targetSpeed
        try {
            audioTrack?.let { t ->
                if (t.state == AudioTrack.STATE_INITIALIZED) {
                    t.playbackParams = android.media.PlaybackParams().setPitch(appliedPitch).setSpeed(appliedSpeed)
                }
            }
        } catch (e: Exception) { Log.w(TAG, "voice tuning not supported: " + e.message) }
    }

    init {
        initAudioTrack()
        loadVoiceTarget()
    }

    private fun initAudioTrack() {
        val minBufferSize = AudioTrack.getMinBufferSize(SAMPLE_RATE, CHANNEL_CONFIG, AUDIO_FORMAT)
        // 96,000 bytes = 2 full seconds of 24kHz 16-bit mono PCM headroom.
        // Guarantees zero buffer underruns across network jitter and prevents deadlock.
        val bufferSize = maxOf(minBufferSize * 8, 96000)

        // USAGE_MEDIA maps to STREAM_MUSIC, ensuring audio plays strictly through the
        // phone's LOUDSPEAKER (or connected headphones), NEVER the call earpiece speaker.
        val attributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()

        val format = AudioFormat.Builder()
            .setSampleRate(SAMPLE_RATE)
            .setChannelMask(CHANNEL_CONFIG)
            .setEncoding(AUDIO_FORMAT)
            .build()

        // Standard performance mode prevents MediaTek/Qualcomm FastMixer DMA ring buffer underrun loops ("aaaaaaaa")
        val track = AudioTrack.Builder()
            .setAudioAttributes(attributes)
            .setAudioFormat(format)
            .setBufferSizeInBytes(bufferSize)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()

        audioTrack = track
    }

    private val isTurnComplete = AtomicBoolean(false)

    fun notifyTurnComplete() {
        isTurnComplete.set(true)
    }

    fun start() {
        if (isRunning.get()) return
        isRunning.set(true)

        playbackThread = Thread {
            try {
                android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_URGENT_AUDIO)
            } catch (_: Exception) {}
            var silenceCounter = 0
            while (isRunning.get()) {
                try {
                    // If not currently playing, wait for chunks and start AudioTrack before writing
                    if (!isPlayingState.get()) {
                        val firstChunk = audioQueue.poll(30, TimeUnit.MILLISECONDS)
                        if (firstChunk != null && firstChunk.isNotEmpty()) {
                            isTurnComplete.set(false)
                            isPlayingState.set(true)
                            silenceCounter = 0
                            onPlaybackStateChanged(true)

                            // Start hardware track immediately so write() streams smoothly without blocking
                            synchronized(trackLock) {
                                audioTrack?.let { track ->
                                    if (track.state == AudioTrack.STATE_INITIALIZED && track.playState != AudioTrack.PLAYSTATE_PLAYING) {
                                        try {
                                            track.play()
                                        } catch (e: Exception) {
                                            Log.e(TAG, "Error calling play(): ${e.message}")
                                        }
                                    }
                                }
                            }

                            writeToTrack(firstChunk)
                            val amplitude = AudioUtils.calculateRmsNormalized(firstChunk, firstChunk.size)
                            onPlaybackAmplitude(amplitude)
                        }
                        continue
                    }

                    // Currently playing: stream incoming chunks to the hardware AudioTrack
                    val chunk = audioQueue.poll(20, TimeUnit.MILLISECONDS)
                    if (chunk != null && chunk.isNotEmpty()) {
                        silenceCounter = 0
                        val amplitude = AudioUtils.calculateRmsNormalized(chunk, chunk.size)
                        onPlaybackAmplitude(amplitude)

                        writeToTrack(chunk)
                    } else {
                        silenceCounter++
                        // Clean turn completion:
                        // 1. If Gemini signaled turnComplete: wait 8 cycles (~160ms) of empty queue
                        //    so the hardware AudioTrack buffer has rendered out to the speaker cleanly.
                        // 2. If Gemini is still generating (turnComplete not yet received): wait 40 cycles (~800ms)
                        //    to tolerate normal chunk gaps without stalling the mic.
                        val shouldFinish = (isTurnComplete.get() && silenceCounter >= 8) || (silenceCounter >= 40)

                        if (shouldFinish && isPlayingState.get()) {
                            isPlayingState.set(false)
                            onPlaybackStateChanged(false)
                            onPlaybackAmplitude(0f)
                        }
                    }
                } catch (e: InterruptedException) {
                    break
                } catch (e: Exception) {
                    Log.e(TAG, "Error in playback worker: ${e.message}")
                }
            }
        }.apply {
            priority = Thread.MAX_PRIORITY
            start()
        }
    }

    fun enqueueAudio(pcmData: ByteArray) {
        if (pcmData.size >= 16) {
            val validLen = pcmData.size and 1.inv()
            val aligned = if (validLen == pcmData.size) pcmData else pcmData.copyOf(validLen)
            audioQueue.offer(aligned)
        }
    }

    /**
     * Instantly flushes audio playback upon interruption.
     */
    fun flush() {
        audioQueue.clear()
        isTurnComplete.set(true)
        synchronized(trackLock) {
            try {
                audioTrack?.let {
                    if (it.state == AudioTrack.STATE_INITIALIZED) {
                        try { it.pause() } catch (_: Exception) {}
                        try { it.flush() } catch (_: Exception) {}
                        try { it.stop() } catch (_: Exception) {}
                    }
                }
            } catch (e: Exception) {
                Log.e(TAG, "Error flushing AudioTrack: ${e.message}")
            }
        }
        if (isPlayingState.getAndSet(false)) {
            onPlaybackStateChanged(false)
            onPlaybackAmplitude(0f)
        }
    }

    fun isPlaying(): Boolean = isPlayingState.get() || !audioQueue.isEmpty()

    fun release() {
        isRunning.set(false)
        playbackThread?.interrupt()
        playbackThread = null
        audioQueue.clear()

        synchronized(trackLock) {
            try {
                audioTrack?.let {
                    if (it.playState == AudioTrack.PLAYSTATE_PLAYING) {
                        it.stop()
                    }
                    it.release()
                }
            } catch (e: Exception) {
                Log.e(TAG, "Error releasing AudioTrack: ${e.message}")
            } finally {
                audioTrack = null
            }
        }
    }

    private fun writeToTrack(chunk: ByteArray) {
        tuneVoice(chunk)
        synchronized(trackLock) {
            var track = audioTrack
            if (track == null || track.state != AudioTrack.STATE_INITIALIZED) {
                initAudioTrack()
                track = audioTrack
            }
            track?.let { t ->
                if (t.state == AudioTrack.STATE_INITIALIZED && t.playState != AudioTrack.PLAYSTATE_PLAYING) {
                    try { t.play() } catch (_: Exception) {}
                }
                val written = t.write(chunk, 0, chunk.size)
                if (written < 0) {
                    Log.w(TAG, "AudioTrack write failed ($written). Reinitializing AudioTrack...")
                    try { t.release() } catch (_: Exception) {}
                    initAudioTrack()
                    audioTrack?.let { reloaded ->
                        try {
                            if (reloaded.state == AudioTrack.STATE_INITIALIZED) {
                                reloaded.play()
                                reloaded.write(chunk, 0, chunk.size)
                            }
                        } catch (e: Exception) {
                            Log.e(TAG, "Error playing recreated track: ${e.message}")
                        }
                    }
                }
            }
        }
    }
}
