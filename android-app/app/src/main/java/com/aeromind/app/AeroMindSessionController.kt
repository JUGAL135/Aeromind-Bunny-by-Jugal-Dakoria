package com.aeromind.app

import android.content.Context
import android.content.Intent
import com.aeromind.app.capture.ScreenCaptureService
import com.aeromind.app.data.SharedProtocolConfig
import com.aeromind.app.data.SharedProtocolLoader
import com.aeromind.app.overlay.FloatingOverlayService
import com.aeromind.app.safety.SafetyGuard
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow

sealed interface OverlayCommand {
    data class DrawAnnotation(
        val shape: String,
        val xNorm: Float,
        val yNorm: Float,
        val wNorm: Float,
        val hNorm: Float,
        val label: String,
        val durationSec: Int
    ) : OverlayCommand

    data class ShowTouchRipple(
        val xNorm: Float,
        val yNorm: Float,
        val actionType: String
    ) : OverlayCommand

    data object ClearAll : OverlayCommand
}

/**
 * Shared state hub bridging MainActivity, ScreenCaptureService, GeminiLiveClient,
 * AeroAccessibilityService, and FloatingOverlayService.
 */
object AeroMindSessionController {

    private val _isSessionActive = MutableStateFlow(false)
    val isSessionActive: StateFlow<Boolean> = _isSessionActive.asStateFlow()

    private val _currentTone = MutableStateFlow("calm")
    val currentTone: StateFlow<String> = _currentTone.asStateFlow()

    private val _statusText = MutableStateFlow("Ready")
    val statusText: StateFlow<String> = _statusText.asStateFlow()

    private val _audioLevel = MutableStateFlow(0f)
    val audioLevel: StateFlow<Float> = _audioLevel.asStateFlow()

    private val _isMuted = MutableStateFlow(false)
    val isMuted: StateFlow<Boolean> = _isMuted.asStateFlow()

    private val _lastError = MutableStateFlow<String?>(null)
    val lastError: StateFlow<String?> = _lastError.asStateFlow()

    private val _overlayCommands = MutableSharedFlow<OverlayCommand>(extraBufferCapacity = 32)
    val overlayCommands: SharedFlow<OverlayCommand> = _overlayCommands.asSharedFlow()

    private val _outgoingTextCommands = MutableSharedFlow<String>(extraBufferCapacity = 16)
    val outgoingTextCommands: SharedFlow<String> = _outgoingTextCommands.asSharedFlow()

    @Volatile
    private var cachedProtocol: SharedProtocolConfig? = null

    fun getProtocol(context: Context): SharedProtocolConfig {
        return cachedProtocol ?: synchronized(this) {
            cachedProtocol ?: SharedProtocolLoader.load(context.applicationContext).also {
                cachedProtocol = it
            }
        }
    }

    fun setSessionActive(active: Boolean) {
        _isSessionActive.value = active
        if (!active) {
            _audioLevel.value = 0f
        }
    }

    fun updateTone(tone: String, status: String) {
        _currentTone.value = tone.lowercase()
        _statusText.value = status
    }

    fun setStatus(status: String) {
        _statusText.value = status
    }

    fun updateAudioLevel(level: Float) {
        _audioLevel.value = level.coerceIn(0f, 1f)
    }

    fun setMuted(muted: Boolean) {
        _isMuted.value = muted
        if (muted) _audioLevel.value = 0f
    }

    fun setError(message: String?) {
        _lastError.value = message
        if (!message.isNullOrBlank()) {
            _statusText.value = message.take(52)
        }
    }

    fun emitAnnotation(
        shape: String,
        xNorm: Float,
        yNorm: Float,
        wNorm: Float,
        hNorm: Float,
        label: String,
        durationSec: Int
    ) {
        _overlayCommands.tryEmit(
            OverlayCommand.DrawAnnotation(shape, xNorm, yNorm, wNorm, hNorm, label, durationSec)
        )
    }

    fun emitTouchRipple(xNorm: Float, yNorm: Float, actionType: String) {
        _overlayCommands.tryEmit(OverlayCommand.ShowTouchRipple(xNorm, yNorm, actionType))
    }

    fun clearOverlay() {
        _overlayCommands.tryEmit(OverlayCommand.ClearAll)
    }

    fun sendTextCommand(text: String) {
        val trimmed = text.trim()
        if (trimmed.isNotEmpty()) {
            _outgoingTextCommands.tryEmit(trimmed)
        }
    }

    fun stopAll(context: Context, reason: String = "Stopped by user") {
        SafetyGuard.triggerEmergencyStop(reason)
        clearOverlay()
        _currentTone.value = "rushed"
        _statusText.value = reason
        _isSessionActive.value = false
        context.stopService(Intent(context, ScreenCaptureService::class.java))
        context.stopService(Intent(context, FloatingOverlayService::class.java))
    }
}
