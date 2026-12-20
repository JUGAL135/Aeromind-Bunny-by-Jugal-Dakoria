package com.aeromind.app.control

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.DisplayMetrics
import android.view.KeyEvent
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import com.aeromind.app.AeroMindSessionController
import com.aeromind.app.safety.SafetyGuard
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONObject
import kotlin.coroutines.resume

/**
 * AccessibilityService providing Bezier touch gestures, Unicode text insertion,
 * system navigation, app launching, and Volume-Down double-press emergency stop.
 */
class AeroAccessibilityService : AccessibilityService() {

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onUnbind(intent: Intent?): Boolean {
        if (instance === this) {
            instance = null
        }
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instance === this) {
            instance = null
        }
        super.onDestroy()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Live screen frames are streamed via ScreenCaptureService; UI tree is queried on-demand.
    }

    override fun onInterrupt() {
        // Required override; SafetyGuard manages active execution cancellation.
    }

    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_VOLUME_DOWN && event.action == KeyEvent.ACTION_DOWN) {
            val triggered = SafetyGuard.registerVolumeDownPress()
            if (triggered) {
                AeroMindSessionController.stopAll(this, "Emergency stop: Volume-Down x2")
                return true
            }
        }
        return super.onKeyEvent(event)
    }

    fun getScreenMetrics(): ScreenMetrics {
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.currentWindowMetrics.bounds
            ScreenMetrics(bounds.width(), bounds.height())
        } else {
            @Suppress("DEPRECATION")
            val dm = DisplayMetrics().also { wm.defaultDisplay.getRealMetrics(it) }
            ScreenMetrics(dm.widthPixels, dm.heightPixels)
        }
    }

    suspend fun tapOrClick(
        xNorm: Float,
        yNorm: Float,
        actionType: String = "single"
    ): JSONObject {
        if (SafetyGuard.isAborted.value) {
            return JSONObject().put("ok", false).put("aborted", true)
        }
        val metrics = getScreenMetrics()
        val action = actionType.lowercase()
        AeroMindSessionController.emitTouchRipple(xNorm, yNorm, action)

        val builder = GestureDescription.Builder()
        val path = TouchPhysics.buildTapPath(xNorm, yNorm, metrics)
        if (action == "double") {
            builder.addStroke(GestureDescription.StrokeDescription(path, 0L, 60L))
            builder.addStroke(GestureDescription.StrokeDescription(path, 120L, 60L))
        } else {
            val duration = TouchPhysics.tapDurationMs(action)
            builder.addStroke(GestureDescription.StrokeDescription(path, 0L, duration))
        }

        val ok = dispatchGestureSuspend(builder.build())
        val (px, py) = TouchPhysics.normToScreen(xNorm, yNorm, metrics)
        return JSONObject()
            .put("ok", ok)
            .put("action_type", action)
            .put("pixel_x", px.toDouble())
            .put("pixel_y", py.toDouble())
    }

    suspend fun swipeOrScroll(
        startX: Float,
        startY: Float,
        endX: Float,
        endY: Float,
        durationMs: Int = 350
    ): JSONObject {
        if (SafetyGuard.isAborted.value) {
            return JSONObject().put("ok", false).put("aborted", true)
        }
        val metrics = getScreenMetrics()
        val preset = SafetyGuard.speedPreset.value
        val path = TouchPhysics.buildBezierSwipePath(
            startX, startY, endX, endY, metrics, preset
        )
        val adjustedMs = TouchPhysics.adjustedDurationMs(durationMs, preset)
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0L, adjustedMs))
            .build()

        val ok = dispatchGestureSuspend(gesture)
        return JSONObject()
            .put("ok", ok)
            .put("duration_ms", adjustedMs)
    }

    fun typeText(text: String, pressEnter: Boolean = false, clearFirst: Boolean = false): JSONObject {
        if (SafetyGuard.isAborted.value) {
            return JSONObject().put("ok", false).put("aborted", true)
        }
        val root = rootInActiveWindow
            ?: return JSONObject().put("ok", false).put("error", "No active window root found.")

        val target = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            ?: findFirstEditable(root)
            ?: return JSONObject().put("ok", false).put("error", "No focused editable input field found.")

        val existing = if (clearFirst || (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && target.isShowingHintText)) {
            ""
        } else {
            target.text?.toString().orEmpty()
        }
        val combined = if (existing.isEmpty()) text else "$existing$text"

        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, combined)
        }
        var ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)

        // Fallback via clipboard paste if custom WebView/Compose node rejects ACTION_SET_TEXT
        if (!ok) {
            val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            clipboard.setPrimaryClip(ClipData.newPlainText("AeroMind", text))
            target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
            ok = target.performAction(AccessibilityNodeInfo.ACTION_PASTE)
        }

        if (ok && pressEnter && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            target.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
        }

        return JSONObject()
            .put("ok", ok)
            .put("chars", text.length)
    }

    fun systemNav(action: String): JSONObject {
        val globalAction = when (action.lowercase().trim()) {
            "back" -> GLOBAL_ACTION_BACK
            "home" -> GLOBAL_ACTION_HOME
            "recents", "overview" -> GLOBAL_ACTION_RECENTS
            "notifications" -> GLOBAL_ACTION_NOTIFICATIONS
            "quick_settings" -> GLOBAL_ACTION_QUICK_SETTINGS
            else -> null
        } ?: return JSONObject()
            .put("ok", false)
            .put("error", "Unsupported Android navigation action: $action")

        val ok = performGlobalAction(globalAction)
        return JSONObject().put("ok", ok).put("action", action)
    }

    fun openApp(appName: String): JSONObject {
        val query = appName.trim()
        if (query.isEmpty()) {
            return JSONObject().put("ok", false).put("error", "Empty app_name.")
        }

        if (query.startsWith("http://") || query.startsWith("https://")) {
            val parsed = Uri.parse(query)
            val host = parsed.host?.lowercase().orEmpty()
            if (host.isEmpty() || host == "169.254.169.254" || host.startsWith("169.254.") ||
                query.contains('\n') || query.contains('\r')
            ) {
                return JSONObject().put("ok", false).put("blocked", true).put("error", "Blocked unsafe URL target.")
            }
            val intent = Intent(Intent.ACTION_VIEW, parsed).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            return runCatching {
                startActivity(intent)
                JSONObject().put("ok", true).put("launched", query)
            }.getOrElse {
                JSONObject().put("ok", false).put("error", it.message ?: "Failed to open URL")
            }
        }

        val lower = query.lowercase()
        if (lower == "settings") {
            val intent = Intent(android.provider.Settings.ACTION_SETTINGS).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(intent)
            return JSONObject().put("ok", true).put("launched", "Settings")
        }

        val knownPackages = mapOf(
            "chrome" to "com.android.chrome",
            "youtube" to "com.google.android.youtube",
            "whatsapp" to "com.whatsapp",
            "gmail" to "com.google.android.gm",
            "notes" to "com.google.android.keep",
            "keep" to "com.google.android.keep",
            "docs" to "com.google.android.apps.docs.editors.docs",
            "calculator" to "com.google.android.calculator",
            "maps" to "com.google.android.apps.maps"
        )

        val pm = packageManager
        knownPackages[lower]?.let { pkg ->
            pm.getLaunchIntentForPackage(pkg)?.let { launch ->
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                startActivity(launch)
                return JSONObject().put("ok", true).put("launched", pkg)
            }
        }

        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val resolvedList = pm.queryIntentActivities(mainIntent, 0)
        val match = resolvedList.firstOrNull { info ->
            val label = info.loadLabel(pm).toString().lowercase()
            val pkg = info.activityInfo.packageName.lowercase()
            label == lower || label.contains(lower) || pkg.contains(lower)
        }

        if (match != null) {
            val launch = pm.getLaunchIntentForPackage(match.activityInfo.packageName)
            if (launch != null) {
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                startActivity(launch)
                return JSONObject()
                    .put("ok", true)
                    .put("launched", match.loadLabel(pm).toString())
            }
        }

        return JSONObject()
            .put("ok", false)
            .put("error", "App '$query' not installed or no launcher activity found.")
    }

    fun locateUiElement(query: String): JSONObject {
        val cleaned = query.trim().lowercase()
        if (cleaned.isEmpty()) {
            return JSONObject().put("found", false).put("error", "Empty query.")
        }
        val root = rootInActiveWindow
            ?: return JSONObject().put("found", false).put("error", "No active window root.")

        val metrics = getScreenMetrics()
        val rect = android.graphics.Rect()
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var bestScore = 0
        var bestObj: JSONObject? = null
        var visited = 0

        while (queue.isNotEmpty() && visited < 400) {
            val node = queue.removeFirst()
            visited++
            val label = (node.text?.toString() ?: node.contentDescription?.toString() ?: "").trim()
            if (label.isNotEmpty() && node.isVisibleToUser) {
                val low = label.lowercase()
                val score = when {
                    low == cleaned -> 100
                    low.startsWith(cleaned) -> 85
                    low.contains(cleaned) -> 70
                    else -> 0
                }
                if (score > bestScore) {
                    node.getBoundsInScreen(rect)
                    if (rect.width() > 0 && rect.height() > 0) {
                        bestScore = score
                        val cx = (rect.left + rect.right) / 2f
                        val cy = (rect.top + rect.bottom) / 2f
                        val xNorm = ((cx / metrics.widthPx.coerceAtLeast(1)) * 1000f).coerceIn(0f, 1000f)
                        val yNorm = ((cy / metrics.heightPx.coerceAtLeast(1)) * 1000f).coerceIn(0f, 1000f)
                        bestObj = JSONObject()
                            .put("found", true)
                            .put("name", label)
                            .put("x_norm", xNorm.toDouble())
                            .put("y_norm", yNorm.toDouble())
                    }
                }
            }
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { queue.addLast(it) }
            }
        }
        return bestObj ?: JSONObject().put("found", false).put("query", query)
    }

    fun readScreenText(maxItems: Int = 100): JSONObject {
        val root = rootInActiveWindow
            ?: return JSONObject().put("ok", false).put("error", "No active window root.")
        val cap = maxItems.coerceIn(10, 200)
        val seen = LinkedHashSet<String>()
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var visited = 0
        while (queue.isNotEmpty() && visited < 400 && seen.size < cap) {
            val node = queue.removeFirst()
            visited++
            if (node.isVisibleToUser) {
                val txt = (node.text?.toString() ?: node.contentDescription?.toString() ?: "").trim()
                if (txt.isNotEmpty() && txt.length <= 220) {
                    seen.add(txt)
                }
            }
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { queue.addLast(it) }
            }
        }
        val arr = org.json.JSONArray()
        seen.forEach { arr.put(it) }
        return JSONObject()
            .put("ok", true)
            .put("count", arr.length())
            .put("items", arr)
    }

    fun readClipboard(): JSONObject {
        return runCatching {
            val cb = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            val rawText = cb.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
            val scrubbed = rawText
                .replace(Regex("AIza[0-9A-Za-z\\-_]{20,}"), "[REDACTED_GOOGLE_KEY]")
                .replace(Regex("sk-(?:proj-|live-|test-)?[0-9A-Za-z\\-_]{20,}"), "[REDACTED_API_KEY]")
                .replace(Regex("(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{20,}"), "[REDACTED_GITHUB_TOKEN]")
            val capped = scrubbed.take(8000)
            JSONObject()
                .put("ok", true)
                .put("untrusted_data", true)
                .put("chars", scrubbed.length)
                .put("truncated", scrubbed.length > 8000)
                .put("text", capped)
        }.getOrElse {
            JSONObject().put("ok", false).put("error", it.message ?: "Clipboard read failed.")
        }
    }

    private fun findFirstEditable(node: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        if (node.isEditable && node.isVisibleToUser) return node
        for (i in 0 until node.childCount) {
            val child = node.getChild(i) ?: continue
            val found = findFirstEditable(child)
            if (found != null) return found
        }
        return null
    }

    private suspend fun dispatchGestureSuspend(gesture: GestureDescription): Boolean =
        suspendCancellableCoroutine { cont ->
            val dispatched = dispatchGesture(
                gesture,
                object : GestureResultCallback() {
                    override fun onCompleted(gestureDescription: GestureDescription?) {
                        if (cont.isActive) cont.resume(true)
                    }

                    override fun onCancelled(gestureDescription: GestureDescription?) {
                        if (cont.isActive) cont.resume(false)
                    }
                },
                null
            )
            if (!dispatched && cont.isActive) {
                cont.resume(false)
            }
        }

    companion object {
        @Volatile
        var instance: AeroAccessibilityService? = null
            private set

        fun isServiceEnabled(): Boolean = instance != null
    }
}
