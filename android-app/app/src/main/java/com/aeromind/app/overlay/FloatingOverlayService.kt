package com.aeromind.app.overlay

import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.os.IBinder
import android.os.SystemClock
import android.provider.Settings
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.aeromind.app.AeroMindSessionController
import com.aeromind.app.OverlayCommand
import com.aeromind.app.safety.SafetyGuard
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * SYSTEM_ALERT_WINDOW service hosting:
 * 1) Draggable tone-reactive glass floating pill bar + STOP + inline Approve/Cancel gate
 * 2) Full-screen click-through transparent annotation & touch-ripple canvas
 */
class FloatingOverlayService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private lateinit var windowManager: WindowManager
    private lateinit var annotationCanvas: AnnotationOverlayView
    private lateinit var pillContainer: PillRootView
    private lateinit var pillParams: WindowManager.LayoutParams

    private lateinit var waveformView: WaveformBarsView
    private lateinit var toneBadge: TextView
    private lateinit var statusTextView: TextView
    private lateinit var muteButton: Button
    private lateinit var typeButton: Button
    private lateinit var stopButton: Button
    private lateinit var textDrawer: LinearLayout
    private lateinit var textInput: EditText
    private lateinit var confirmDrawer: LinearLayout
    private lateinit var confirmSummaryText: TextView

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        if (!Settings.canDrawOverlays(this)) {
            stopSelf()
            return
        }

        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager

        setupAnnotationCanvas()
        setupFloatingPill()
        observeSessionFlows()
    }

    private fun setupAnnotationCanvas() {
        annotationCanvas = AnnotationOverlayView(this)
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        )
        windowManager.addView(annotationCanvas, params)
    }

    private fun setupFloatingPill() {
        pillContainer = PillRootView(this)
        pillContainer.orientation = LinearLayout.VERTICAL
        val pad = dp(12)
        pillContainer.setPadding(pad, dp(10), pad, dp(10))

        // Main row
        val mainRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        waveformView = WaveformBarsView(this)
        mainRow.addView(waveformView, LinearLayout.LayoutParams(dp(56), dp(26)).apply {
            marginEnd = dp(8)
        })

        val textCol = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }

        val headerRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        val brand = TextView(this).apply {
            text = "AeroMind"
            setTextColor(Color.parseColor("#F8FAFC"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
        }
        headerRow.addView(brand)

        toneBadge = TextView(this).apply {
            text = "Calm"
            setTextColor(Color.parseColor("#F8FAFC"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 10f)
            setPadding(dp(6), dp(1), dp(6), dp(1))
        }
        headerRow.addView(toneBadge, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { marginStart = dp(6) })

        textCol.addView(headerRow)

        statusTextView = TextView(this).apply {
            text = "Ready"
            setTextColor(Color.parseColor("#CBD5E1"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            maxWidth = dp(150)
        }
        textCol.addView(statusTextView)
        mainRow.addView(textCol, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        muteButton = makePillButton("Mic", "#334155") {
            val next = !AeroMindSessionController.isMuted.value
            AeroMindSessionController.setMuted(next)
        }
        mainRow.addView(muteButton, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            dp(32)
        ).apply { marginStart = dp(6) })

        typeButton = makePillButton("Type", "#334155") {
            toggleTextDrawer()
        }
        mainRow.addView(typeButton, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            dp(32)
        ).apply { marginStart = dp(4) })

        stopButton = makePillButton("STOP", "#DC2626") {
            AeroMindSessionController.stopAll(this, "Stopped via pill STOP")
        }
        mainRow.addView(stopButton, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            dp(32)
        ).apply { marginStart = dp(6) })

        pillContainer.addView(mainRow)

        // Collapsible text input drawer
        textDrawer = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(0, dp(8), 0, dp(2))
        }
        textInput = EditText(this).apply {
            hint = "English, Hindi, or Gujlish..."
            setHintTextColor(Color.parseColor("#94A3B8"))
            setTextColor(Color.parseColor("#F8FAFC"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setBackgroundColor(Color.parseColor("#CC0F172A"))
            setPadding(dp(10), dp(6), dp(10), dp(6))
            imeOptions = EditorInfo.IME_ACTION_SEND
            setSingleLine(true)
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_SEND) {
                    submitTextInput()
                    true
                } else {
                    false
                }
            }
        }
        textDrawer.addView(textInput, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        val sendBtn = makePillButton("Send", "#0284C7") { submitTextInput() }
        textDrawer.addView(sendBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            dp(34)
        ).apply { marginStart = dp(6) })
        pillContainer.addView(textDrawer)

        // Inline Approve / Cancel confirmation gate drawer
        confirmDrawer = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(0, dp(8), 0, dp(2))
        }
        confirmSummaryText = TextView(this).apply {
            setTextColor(Color.parseColor("#FEF08A"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 2
        }
        confirmDrawer.addView(confirmSummaryText, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        val approveBtn = makePillButton("Approve", "#16A34A") {
            SafetyGuard.resolveConfirmation(true)
        }
        val cancelBtn = makePillButton("Cancel", "#475569") {
            SafetyGuard.resolveConfirmation(false)
        }
        confirmDrawer.addView(approveBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            dp(32)
        ).apply { marginStart = dp(6) })
        confirmDrawer.addView(cancelBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            dp(32)
        ).apply { marginStart = dp(4) })
        pillContainer.addView(confirmDrawer)

        pillParams = WindowManager.LayoutParams(
            dp(356),
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            x = 0
            y = dp(42)
        }

        enableDrag(pillContainer)
        windowManager.addView(pillContainer, pillParams)
        applyToneVisual("calm", "Ready")
    }

    private fun observeSessionFlows() {
        val protocol = AeroMindSessionController.getProtocol(this)

        scope.launch {
            AeroMindSessionController.currentTone.collectLatest { tone ->
                val style = protocol.tones[tone]
                val primary = style?.primaryHex ?: "#3B82F6"
                val glow = style?.glowHex ?: "#60A5FA"
                val label = style?.label ?: tone.replaceFirstChar { it.uppercase() }
                val energy = style?.waveformEnergy ?: 0.5f

                toneBadge.text = label
                pillContainer.setToneColors(Color.parseColor(primary), Color.parseColor(glow))
                waveformView.setTone(Color.parseColor(glow), energy)
                annotationCanvas.setAccentColor(Color.parseColor(primary))
            }
        }

        scope.launch {
            AeroMindSessionController.statusText.collectLatest { status ->
                statusTextView.text = status
            }
        }

        scope.launch {
            AeroMindSessionController.audioLevel.collectLatest { level ->
                waveformView.setAudioLevel(level, AeroMindSessionController.isSessionActive.value)
            }
        }

        scope.launch {
            AeroMindSessionController.isMuted.collectLatest { muted ->
                muteButton.text = if (muted) "Muted" else "Mic"
                muteButton.setBackgroundColor(
                    Color.parseColor(if (muted) "#B45309" else "#334155")
                )
            }
        }

        scope.launch {
            SafetyGuard.pendingConfirmation.collectLatest { req ->
                if (req != null) {
                    confirmSummaryText.text = "Confirm: ${req.summary}"
                    confirmDrawer.visibility = View.VISIBLE
                    pillContainer.setToneColors(
                        Color.parseColor("#EAB308"),
                        Color.parseColor("#FACC15")
                    )
                } else {
                    confirmDrawer.visibility = View.GONE
                }
            }
        }

        scope.launch {
            AeroMindSessionController.overlayCommands.collectLatest { cmd ->
                when (cmd) {
                    is OverlayCommand.DrawAnnotation -> annotationCanvas.addAnnotation(cmd)
                    is OverlayCommand.ShowTouchRipple -> annotationCanvas.addRipple(cmd)
                    OverlayCommand.ClearAll -> annotationCanvas.clearAll()
                }
            }
        }
    }

    private fun applyToneVisual(tone: String, status: String) {
        val style = AeroMindSessionController.getProtocol(this).tones[tone]
        val primary = Color.parseColor(style?.primaryHex ?: "#3B82F6")
        val glow = Color.parseColor(style?.glowHex ?: "#60A5FA")
        toneBadge.text = style?.label ?: "Calm"
        statusTextView.text = status
        pillContainer.setToneColors(primary, glow)
        waveformView.setTone(glow, style?.waveformEnergy ?: 0.5f)
    }

    private fun toggleTextDrawer() {
        val show = textDrawer.visibility != View.VISIBLE
        textDrawer.visibility = if (show) View.VISIBLE else View.GONE
        setPillFocusable(show)
        if (show) {
            textInput.requestFocus()
            val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
            imm.showSoftInput(textInput, InputMethodManager.SHOW_IMPLICIT)
        }
    }

    private fun submitTextInput() {
        val txt = textInput.text?.toString()?.trim().orEmpty()
        if (txt.isEmpty()) return
        textInput.setText("")
        textDrawer.visibility = View.GONE
        setPillFocusable(false)
        AeroMindSessionController.sendTextCommand(txt)
    }

    private fun setPillFocusable(focusable: Boolean) {
        pillParams.flags = if (focusable) {
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
        } else {
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
        }
        runCatching { windowManager.updateViewLayout(pillContainer, pillParams) }
    }

    private fun makePillButton(label: String, colorHex: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            isAllCaps = false
            setTextColor(Color.parseColor("#F8FAFC"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            setBackgroundColor(Color.parseColor(colorHex))
            setPadding(dp(8), dp(2), dp(8), dp(2))
            minWidth = 0
            minimumWidth = 0
            minHeight = 0
            minimumHeight = 0
            setOnClickListener { onClick() }
        }
    }

    private fun enableDrag(view: View) {
        var initialX = 0
        var initialY = 0
        var initialTouchX = 0f
        var initialTouchY = 0f

        view.setOnTouchListener { _, event ->
            when (event.action) {
                MotionEvent.ACTION_DOWN -> {
                    initialX = pillParams.x
                    initialY = pillParams.y
                    initialTouchX = event.rawX
                    initialTouchY = event.rawY
                    true
                }

                MotionEvent.ACTION_MOVE -> {
                    pillParams.x = initialX + (event.rawX - initialTouchX).toInt()
                    pillParams.y = initialY + (event.rawY - initialTouchY).toInt()
                    runCatching { windowManager.updateViewLayout(pillContainer, pillParams) }
                    true
                }

                else -> false
            }
        }
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            resources.displayMetrics
        ).toInt()

    override fun onDestroy() {
        scope.cancel()
        if (::windowManager.isInitialized) {
            if (::pillContainer.isInitialized) {
                runCatching { windowManager.removeViewImmediate(pillContainer) }
            }
            if (::annotationCanvas.isInitialized) {
                runCatching { windowManager.removeViewImmediate(annotationCanvas) }
            }
        }
        super.onDestroy()
    }

    // --- Custom dark-glass container with animated tone-reactive border ---
    private class PillRootView(context: Context) : LinearLayout(context) {
        private var primaryColor = Color.parseColor("#3B82F6")
        private var glowColor = Color.parseColor("#60A5FA")

        private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 4f
        }
        private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 10f
        }
        private val rect = RectF()

        init {
            setWillNotDraw(false)
        }

        fun setToneColors(primary: Int, glow: Int) {
            primaryColor = primary
            glowColor = glow
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            rect.set(6f, 6f, width - 6f, height - 6f)
            val radius = 44f

            val pulse = 0.5f + 0.5f * sin(SystemClock.uptimeMillis() / 320.0).toFloat()
            glowPaint.color = glowColor
            glowPaint.alpha = (45 + 65 * pulse).toInt()
            canvas.drawRoundRect(rect, radius, radius, glowPaint)

            bgPaint.shader = LinearGradient(
                0f, 0f, width.toFloat(), height.toFloat(),
                Color.argb(235, 15, 23, 42),
                Color.argb(228, 30, 41, 59),
                Shader.TileMode.CLAMP
            )
            canvas.drawRoundRect(rect, radius, radius, bgPaint)

            borderPaint.color = primaryColor
            borderPaint.alpha = (180 + 70 * pulse).toInt()
            canvas.drawRoundRect(rect, radius, radius, borderPaint)

            super.onDraw(canvas)
            postInvalidateDelayed(50L)
        }
    }

    // --- Tone-reactive animated audio waveform bars ---
    private class WaveformBarsView(context: Context) : View(context) {
        private var barColor = Color.parseColor("#60A5FA")
        private var energy = 0.45f
        private var level = 0.1f
        private var active = false
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val barRect = RectF()

        fun setTone(color: Int, toneEnergy: Float) {
            barColor = color
            energy = toneEnergy.coerceIn(0.2f, 1f)
            invalidate()
        }

        fun setAudioLevel(audioLevel: Float, isActive: Boolean) {
            active = isActive
            level = level * 0.55f + audioLevel.coerceIn(0.08f, 1f) * 0.45f
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val bars = 7
            val barW = width / (bars * 1.8f)
            val gap = (width - bars * barW) / max(1, bars - 1)
            val midY = height / 2f
            val t = SystemClock.uptimeMillis() / (180.0 / energy)

            paint.color = barColor
            paint.alpha = if (active) 240 else 140

            for (i in 0 until bars) {
                val wave = 0.5f + 0.5f * sin(t + i * 0.85).toFloat()
                val amp = if (active) {
                    (0.22f + 0.78f * level) * (0.45f + 0.55f * wave)
                } else {
                    0.18f + 0.08f * wave
                }
                val barH = max(8f, amp * (height - 4f))
                val x = i * (barW + gap)
                barRect.set(x, midY - barH / 2f, x + barW, midY + barH / 2f)
                canvas.drawRoundRect(barRect, barW / 2f, barW / 2f, paint)
            }
            postInvalidateDelayed(40L)
        }
    }

    // --- Click-through full-screen transparent annotation & ripple canvas ---
    private class AnnotationOverlayView(context: Context) : View(context) {
        private data class AnnItem(
            val cmd: OverlayCommand.DrawAnnotation,
            val color: Int,
            val createdMs: Long
        )

        private data class RippleItem(
            val cmd: OverlayCommand.ShowTouchRipple,
            val color: Int,
            val createdMs: Long
        )

        private val annotations = mutableListOf<AnnItem>()
        private val ripples = mutableListOf<RippleItem>()
        private var accentColor = Color.parseColor("#14B8A6")

        private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
        private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
        private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 36f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            textAlign = Paint.Align.CENTER
        }

        fun setAccentColor(color: Int) {
            accentColor = color
        }

        fun addAnnotation(cmd: OverlayCommand.DrawAnnotation) {
            annotations.add(AnnItem(cmd, accentColor, SystemClock.uptimeMillis()))
            invalidate()
        }

        fun addRipple(cmd: OverlayCommand.ShowTouchRipple) {
            ripples.add(RippleItem(cmd, Color.parseColor("#60A5FA"), SystemClock.uptimeMillis()))
            invalidate()
        }

        fun clearAll() {
            annotations.clear()
            ripples.clear()
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val now = SystemClock.uptimeMillis()
            annotations.removeAll { now - it.createdMs >= it.cmd.durationSec * 1000L }
            ripples.removeAll { now - it.createdMs >= 1000L }

            if (annotations.isEmpty() && ripples.isEmpty()) return

            val w = width.toFloat().coerceAtLeast(1f)
            val h = height.toFloat().coerceAtLeast(1f)

            for (item in annotations) {
                val c = item.cmd
                val elapsed = (now - item.createdMs) / 1000f
                val remain = c.durationSec - elapsed
                val alpha = min(1f, min(elapsed / 0.2f, remain / 0.4f)).coerceIn(0f, 1f)
                val pulse = 1f + 0.04f * sin(elapsed * 5f)

                val px = (c.xNorm.coerceIn(0f, 1000f) / 1000f) * w
                val py = (c.yNorm.coerceIn(0f, 1000f) / 1000f) * h
                val pw = max(48f, (c.wNorm.coerceIn(10f, 1000f) / 1000f) * w) * pulse
                val ph = max(48f, (c.hNorm.coerceIn(10f, 1000f) / 1000f) * h) * pulse

                strokePaint.color = item.color
                strokePaint.alpha = (235 * alpha).toInt()
                strokePaint.strokeWidth = 7f
                fillPaint.color = item.color
                fillPaint.alpha = (28 * alpha).toInt()

                var labelY = py - 24f
                when (c.shape.lowercase()) {
                    "circle" -> {
                        val oval = RectF(px - pw / 2f, py - ph / 2f, px + pw / 2f, py + ph / 2f)
                        canvas.drawOval(oval, fillPaint)
                        canvas.drawOval(oval, strokePaint)
                        labelY = oval.top - 18f
                    }
                    "arrow" -> {
                        val sx = px - pw * 0.6f
                        val sy = py - ph * 0.6f
                        canvas.drawLine(sx, sy, px, py, strokePaint)
                        val ang = atan2((py - sy).toDouble(), (px - sx).toDouble())
                        val head = Path().apply {
                            moveTo(px, py)
                            lineTo((px - 32 * cos(ang - 0.45)).toFloat(), (py - 32 * sin(ang - 0.45)).toFloat())
                            lineTo((px - 32 * cos(ang + 0.45)).toFloat(), (py - 32 * sin(ang + 0.45)).toFloat())
                            close()
                        }
                        fillPaint.alpha = (235 * alpha).toInt()
                        canvas.drawPath(head, fillPaint)
                        labelY = sy - 18f
                    }
                    "label" -> labelY = py
                    else -> {
                        val rect = RectF(px, py, px + pw, py + ph)
                        canvas.drawRoundRect(rect, 22f, 22f, fillPaint)
                        canvas.drawRoundRect(rect, 22f, 22f, strokePaint)
                        labelY = rect.top - 18f
                    }
                }

                if (c.label.isNotBlank()) {
                    val tw = textPaint.measureText(c.label)
                    val pillW = tw + 44f
                    val pillH = 62f
                    val lx = px.coerceIn(pillW / 2f + 16f, w - pillW / 2f - 16f)
                    val ly = labelY.coerceIn(pillH + 16f, h - 16f)
                    val pillRect = RectF(lx - pillW / 2f, ly - pillH, lx + pillW / 2f, ly)

                    fillPaint.color = Color.rgb(15, 23, 42)
                    fillPaint.alpha = (225 * alpha).toInt()
                    canvas.drawRoundRect(pillRect, pillH / 2f, pillH / 2f, fillPaint)

                    strokePaint.strokeWidth = 3f
                    canvas.drawRoundRect(pillRect, pillH / 2f, pillH / 2f, strokePaint)

                    textPaint.color = Color.WHITE
                    textPaint.alpha = (255 * alpha).toInt()
                    canvas.drawText(c.label, lx, pillRect.centerY() + 12f, textPaint)
                }
            }

            for (rip in ripples) {
                val p = ((now - rip.createdMs) / 1000f).coerceIn(0f, 1f)
                val alpha = 1f - p
                val radius = 16f + 72f * (1f - (1f - p) * (1f - p) * (1f - p))
                val cx = (rip.cmd.xNorm.coerceIn(0f, 1000f) / 1000f) * w
                val cy = (rip.cmd.yNorm.coerceIn(0f, 1000f) / 1000f) * h

                strokePaint.color = rip.color
                strokePaint.strokeWidth = 6f
                strokePaint.alpha = (220 * alpha).toInt()
                canvas.drawCircle(cx, cy, radius, strokePaint)
            }

            postInvalidateOnAnimation()
        }
    }
}
