package com.aeromind.app.safety

import android.os.SystemClock
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.CopyOnWriteArrayList

data class ConfirmationRequest(
    val id: Long,
    val summary: String
)

/**
 * Coordinates Android safety gates: Volume-Down double-press hardware emergency stop,
 * inline Approve/Cancel confirmation gate before risky actions, and active abort flags.
 */
object SafetyGuard {

    private const val DOUBLE_PRESS_WINDOW_MS = 800L
    private const val CONFIRMATION_TIMEOUT_MS = 60_000L

    private val _isAborted = MutableStateFlow(false)
    val isAborted: StateFlow<Boolean> = _isAborted.asStateFlow()

    private val _pendingConfirmation = MutableStateFlow<ConfirmationRequest?>(null)
    val pendingConfirmation: StateFlow<ConfirmationRequest?> = _pendingConfirmation.asStateFlow()

    private val _speedPreset = MutableStateFlow("balanced")
    val speedPreset: StateFlow<String> = _speedPreset.asStateFlow()

    @Volatile
    private var lastVolumeDownMs: Long = 0L

    @Volatile
    private var pendingDeferred: CompletableDeferred<Boolean>? = null

    private var nextConfirmId = 1L
    private val stopListeners = CopyOnWriteArrayList<(String) -> Unit>()

    fun addEmergencyStopListener(listener: (String) -> Unit) {
        stopListeners.addIfAbsent(listener)
    }

    fun removeEmergencyStopListener(listener: (String) -> Unit) {
        stopListeners.remove(listener)
    }

    fun resetForSession() {
        _isAborted.value = false
        lastVolumeDownMs = 0L
        resolveConfirmation(false)
    }

    fun setSpeedPreset(preset: String) {
        val normalized = preset.lowercase()
        if (normalized in setOf("slow", "balanced", "fast")) {
            _speedPreset.value = normalized
        }
    }

    /**
     * Records a Volume-Down key press. If pressed twice within 800ms, triggers immediate
     * emergency stop and returns true so the key event can be intercepted.
     */
    fun registerVolumeDownPress(nowMs: Long = SystemClock.uptimeMillis()): Boolean {
        val delta = nowMs - lastVolumeDownMs
        if (lastVolumeDownMs > 0L && delta in 1L..DOUBLE_PRESS_WINDOW_MS) {
            lastVolumeDownMs = 0L
            triggerEmergencyStop("Volume-Down double press")
            return true
        }
        lastVolumeDownMs = nowMs
        return false
    }

    fun triggerEmergencyStop(reason: String) {
        _isAborted.value = true
        pendingDeferred?.complete(false)
        pendingDeferred = null
        _pendingConfirmation.value = null
        stopListeners.forEach { listener ->
            runCatching { listener(reason) }
        }
    }

    suspend fun requestConfirmation(summary: String): Boolean {
        if (_isAborted.value) return false

        pendingDeferred?.complete(false)
        val deferred = CompletableDeferred<Boolean>()
        pendingDeferred = deferred
        _pendingConfirmation.value = ConfirmationRequest(
            id = nextConfirmId++,
            summary = summary
        )

        val approved = withTimeoutOrNull(CONFIRMATION_TIMEOUT_MS) {
            deferred.await()
        } ?: false

        if (pendingDeferred === deferred) {
            pendingDeferred = null
            _pendingConfirmation.value = null
        }
        return approved && !_isAborted.value
    }

    fun resolveConfirmation(approved: Boolean) {
        val deferred = pendingDeferred
        pendingDeferred = null
        _pendingConfirmation.value = null
        deferred?.complete(approved)
    }
}
