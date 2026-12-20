package com.aeromind.app.audio

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.util.Log
import com.aeromind.app.AeroMindSessionController
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.sqrt

/**
 * Bidirectional Android audio pipeline:
 * - AudioRecord: 16kHz mono PCM16 LE mic stream with optional hardware AEC
 * - AudioTrack:  24kHz mono PCM16 LE speaker playback with instant barge-in queue flush
 */
class AudioStreamManager(
    private val inputSampleRate: Int = 16000,
    private val outputSampleRate: Int = 24000,
    private val onMicChunk: (ByteArray) -> Unit
) {

    private val running = AtomicBoolean(false)
    private val playbackQueue = ConcurrentLinkedQueue<ByteArray>()

    private var audioRecord: AudioRecord? = null
    private var aec: AcousticEchoCanceler? = null
    private var audioTrack: AudioTrack? = null
    private var recordThread: Thread? = null
    private var playbackThread: Thread? = null

    @SuppressLint("MissingPermission")
    fun start(): Boolean {
        if (running.get()) return true

        val chunkBytes = (inputSampleRate * 2 * 100) / 1000 // 100ms = 3200 bytes @ 16kHz
        val minRecBuf = AudioRecord.getMinBufferSize(
            inputSampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(chunkBytes * 4)

        val record = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                inputSampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                minRecBuf
            )
        } catch (e: Exception) {
            Log.e(TAG, "Failed to create AudioRecord", e)
            return false
        }

        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            return false
        }

        if (AcousticEchoCanceler.isAvailable()) {
            runCatching {
                aec = AcousticEchoCanceler.create(record.audioSessionId)?.apply { enabled = true }
            }
        }

        val minPlayBuf = AudioTrack.getMinBufferSize(
            outputSampleRate,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(outputSampleRate * 2 / 5)

        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(outputSampleRate)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setBufferSizeInBytes(minPlayBuf)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()

        audioRecord = record
        audioTrack = track
        running.set(true)

        record.startRecording()
        track.play()

        recordThread = Thread({
            val buf = ByteArray(chunkBytes)
            while (running.get()) {
                val read = record.read(buf, 0, buf.size)
                if (read > 0) {
                    if (!AeroMindSessionController.isMuted.value) {
                        val copy = buf.copyOf(read)
                        AeroMindSessionController.updateAudioLevel(computeRmsLevel(copy))
                        onMicChunk(copy)
                    } else {
                        AeroMindSessionController.updateAudioLevel(0f)
                    }
                }
            }
        }, "AeroMind-AudioIn").apply { start() }

        playbackThread = Thread({
            while (running.get()) {
                val chunk = playbackQueue.poll()
                if (chunk == null) {
                    Thread.sleep(10)
                    continue
                }
                AeroMindSessionController.updateAudioLevel(computeRmsLevel(chunk))
                track.write(chunk, 0, chunk.size)
            }
        }, "AeroMind-AudioOut").apply { start() }

        return true
    }

    fun enqueuePlayback(pcmBytes: ByteArray) {
        if (!running.get() || pcmBytes.isEmpty()) return
        playbackQueue.offer(pcmBytes)
    }

    fun clearPlayback() {
        playbackQueue.clear()
        runCatching {
            audioTrack?.let { track ->
                if (track.state == AudioTrack.STATE_INITIALIZED) {
                    track.pause()
                    track.flush()
                    if (running.get()) {
                        track.play()
                    }
                }
            }
        }
        AeroMindSessionController.updateAudioLevel(0f)
    }

    fun stop() {
        if (!running.getAndSet(false)) return
        clearPlayback()

        runCatching { recordThread?.join(300) }
        runCatching { playbackThread?.join(300) }
        recordThread = null
        playbackThread = null

        runCatching { aec?.release() }
        aec = null

        runCatching {
            audioRecord?.stop()
            audioRecord?.release()
        }
        audioRecord = null

        runCatching {
            audioTrack?.stop()
            audioTrack?.release()
        }
        audioTrack = null
    }

    private fun computeRmsLevel(pcmBytes: ByteArray): Float {
        if (pcmBytes.size < 2) return 0f
        val shorts = ByteBuffer.wrap(pcmBytes).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
        val count = shorts.remaining()
        if (count == 0) return 0f
        var sumSq = 0.0
        for (i in 0 until count) {
            val s = shorts.get(i).toDouble()
            sumSq += s * s
        }
        val rms = sqrt(sumSq / count) / 32768.0
        return (rms * 4.2).toFloat().coerceIn(0f, 1f)
    }

    companion object {
        private const val TAG = "AudioStreamManager"
    }
}
