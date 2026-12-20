package com.aeromind.app.capture

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.DisplayMetrics
import android.view.WindowManager
import androidx.core.app.NotificationCompat
import com.aeromind.app.AeroMindSessionController
import com.aeromind.app.MainActivity
import com.aeromind.app.audio.AudioStreamManager
import com.aeromind.app.data.SecureKeyStore
import com.aeromind.app.live.GeminiLiveClient
import com.aeromind.app.safety.SafetyGuard
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import java.io.ByteArrayOutputStream
import kotlin.math.roundToInt

/**
 * Foreground service (mediaProjection | microphone) capturing the screen at ~1 FPS
 * (max 1280px width, JPEG quality 70) and streaming mic + screen to GeminiLiveClient.
 */
class ScreenCaptureService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var captureThread: HandlerThread? = null
    private var captureHandler: Handler? = null

    private var audioManager: AudioStreamManager? = null
    private var liveClient: GeminiLiveClient? = null
    private var textRelayJob: Job? = null

    private var lastFrameSentMs: Long = 0L

    private val stopListener: (String) -> Unit = {
        liveClient?.cancelActiveTools()
        stopSelf()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        SafetyGuard.addEmergencyStopListener(stopListener)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }

        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
            ?: Activity.RESULT_CANCELED
        val projectionData: Intent? = if (intent != null) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                intent.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
            } else {
                @Suppress("DEPRECATION")
                intent.getParcelableExtra(EXTRA_RESULT_DATA)
            }
        } else {
            null
        }

        val hasProjection = resultCode == Activity.RESULT_OK && projectionData != null
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val fgsTypes = if (hasProjection) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION or
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            } else {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            }
            startForeground(NOTIFICATION_ID, notification, fgsTypes)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }

        val keyStore = SecureKeyStore(this)
        val apiKey = keyStore.getApiKey()
        if (apiKey.isBlank()) {
            AeroMindSessionController.setError("Enter GEMINI_API_KEY first")
            stopSelf()
            return START_NOT_STICKY
        }

        val protocol = AeroMindSessionController.getProtocol(this)
        SafetyGuard.setSpeedPreset(keyStore.getSpeedPreset())

        val client = GeminiLiveClient(
            context = this,
            apiKey = apiKey,
            protocol = protocol,
            onAudioOutput = { pcm -> audioManager?.enqueuePlayback(pcm) },
            onBargeIn = { audioManager?.clearPlayback() }
        )
        liveClient = client

        val audio = AudioStreamManager(
            inputSampleRate = protocol.inputSampleRateHz,
            outputSampleRate = protocol.outputSampleRateHz,
            onMicChunk = { chunk -> client.sendAudioChunk(chunk) }
        )
        audioManager = audio
        audio.start()

        client.connect()

        textRelayJob?.cancel()
        textRelayJob = scope.launch {
            AeroMindSessionController.outgoingTextCommands.collectLatest { text ->
                client.sendTextTurn(text)
            }
        }

        if (resultCode == Activity.RESULT_OK && projectionData != null) {
            startScreenProjection(
                resultCode,
                projectionData,
                protocol.maxFrameWidthPx,
                protocol.jpegQuality,
                protocol.captureFps
            )
        } else {
            AeroMindSessionController.setStatus("Mic active (no screen grant)")
        }

        return START_NOT_STICKY
    }

    private fun startScreenProjection(
        resultCode: Int,
        data: Intent,
        maxWidthPx: Int,
        jpegQuality: Int,
        fps: Double
    ) {
        val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val projection = mpm.getMediaProjection(resultCode, data) ?: return
        mediaProjection = projection

        val thread = HandlerThread("AeroMind-ScreenCapture").apply { start() }
        captureThread = thread
        val handler = Handler(thread.looper)
        captureHandler = handler

        // Android 14+ requires registering callback before createVirtualDisplay
        projection.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() {
                teardownCapture()
            }
        }, handler)

        val (screenW, screenH, densityDpi) = readDisplayDimensions()
        val scale = if (screenW > maxWidthPx) maxWidthPx.toFloat() / screenW.toFloat() else 1f
        val targetW = (screenW * scale).roundToInt().coerceAtLeast(320)
        val targetH = (screenH * scale).roundToInt().coerceAtLeast(320)
        val intervalMs = (1000.0 / fps.coerceAtLeast(0.5)).toLong()

        val reader = ImageReader.newInstance(targetW, targetH, PixelFormat.RGBA_8888, 2)
        imageReader = reader

        reader.setOnImageAvailableListener({ ir ->
            val image = ir.acquireLatestImage() ?: return@setOnImageAvailableListener
            try {
                val now = System.currentTimeMillis()
                if (now - lastFrameSentMs < intervalMs) {
                    return@setOnImageAvailableListener
                }
                lastFrameSentMs = now

                val plane = image.planes[0]
                val buffer = plane.buffer
                val pixelStride = plane.pixelStride
                val rowStride = plane.rowStride
                val rowPadding = rowStride - pixelStride * targetW

                val rawBitmap = Bitmap.createBitmap(
                    targetW + rowPadding / pixelStride,
                    targetH,
                    Bitmap.Config.ARGB_8888
                )
                rawBitmap.copyPixelsFromBuffer(buffer)

                val cropped = if (rowPadding > 0) {
                    Bitmap.createBitmap(rawBitmap, 0, 0, targetW, targetH).also {
                        rawBitmap.recycle()
                    }
                } else {
                    rawBitmap
                }

                val out = ByteArrayOutputStream()
                cropped.compress(Bitmap.CompressFormat.JPEG, jpegQuality, out)
                cropped.recycle()
                liveClient?.sendVideoFrame(out.toByteArray())
            } finally {
                image.close()
            }
        }, handler)

        virtualDisplay = projection.createVirtualDisplay(
            "AeroMindCapture",
            targetW,
            targetH,
            densityDpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface,
            null,
            handler
        )
    }

    private fun readDisplayDimensions(): Triple<Int, Int, Int> {
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val densityDpi = resources.displayMetrics.densityDpi
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.currentWindowMetrics.bounds
            Triple(bounds.width(), bounds.height(), densityDpi)
        } else {
            @Suppress("DEPRECATION")
            val dm = DisplayMetrics().also { wm.defaultDisplay.getRealMetrics(it) }
            Triple(dm.widthPixels, dm.heightPixels, dm.densityDpi)
        }
    }

    private fun teardownCapture() {
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null
        runCatching { imageReader?.close() }
        imageReader = null
        runCatching { mediaProjection?.stop() }
        mediaProjection = null
        runCatching { captureThread?.quitSafely() }
        captureThread = null
        captureHandler = null
    }

    override fun onDestroy() {
        SafetyGuard.removeEmergencyStopListener(stopListener)
        textRelayJob?.cancel()
        teardownCapture()
        audioManager?.stop()
        audioManager = null
        liveClient?.disconnect()
        liveClient = null
        scope.cancel()
        AeroMindSessionController.setSessionActive(false)
        super.onDestroy()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "AeroMind Live Agent",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Active voice and screen assistant session"
            }
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, ScreenCaptureService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("AeroMind Active")
            .setContentText("Listening with live screen & voice (Vol-Down x2 to stop)")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentIntent(openIntent)
            .addAction(android.R.drawable.ic_media_pause, "STOP", stopIntent)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val CHANNEL_ID = "aeromind_live_channel"
        const val NOTIFICATION_ID = 4101
        const val ACTION_STOP = "com.aeromind.app.STOP_SESSION"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"
    }
}
