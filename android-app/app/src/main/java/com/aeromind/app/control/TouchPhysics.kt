package com.aeromind.app.control

import android.graphics.Path
import kotlin.math.hypot
import kotlin.math.min
import kotlin.random.Random

data class ScreenMetrics(
    val widthPx: Int,
    val heightPx: Int
)

/**
 * Cubic Bezier path and coordinate mapper for human-like AccessibilityService touch gestures.
 */
object TouchPhysics {

    fun normToScreen(
        xNorm: Float,
        yNorm: Float,
        metrics: ScreenMetrics,
        marginPx: Float = 2f
    ): Pair<Float, Float> {
        val nx = xNorm.coerceIn(0f, 1000f) / 1000f
        val ny = yNorm.coerceIn(0f, 1000f) / 1000f
        val maxX = (metrics.widthPx - 1).coerceAtLeast(1).toFloat()
        val maxY = (metrics.heightPx - 1).coerceAtLeast(1).toFloat()
        val px = (nx * maxX).coerceIn(marginPx, (maxX - marginPx).coerceAtLeast(marginPx))
        val py = (ny * maxY).coerceIn(marginPx, (maxY - marginPx).coerceAtLeast(marginPx))
        return px to py
    }

    fun buildTapPath(
        xNorm: Float,
        yNorm: Float,
        metrics: ScreenMetrics
    ): Path {
        val (px, py) = normToScreen(xNorm, yNorm, metrics)
        return Path().apply {
            moveTo(px, py)
        }
    }

    fun tapDurationMs(actionType: String): Long = when (actionType.lowercase()) {
        "long_press" -> 650L
        else -> 65L
    }

    fun buildBezierSwipePath(
        startXNorm: Float,
        startYNorm: Float,
        endXNorm: Float,
        endYNorm: Float,
        metrics: ScreenMetrics,
        speedPreset: String = "balanced"
    ): Path {
        val (sx, sy) = normToScreen(startXNorm, startYNorm, metrics)
        val (ex, ey) = normToScreen(endXNorm, endYNorm, metrics)

        val dx = ex - sx
        val dy = ey - sy
        val dist = hypot(dx.toDouble(), dy.toDouble()).toFloat()

        if (dist < 4f) {
            return Path().apply {
                moveTo(sx, sy)
                lineTo(ex, ey)
            }
        }

        val arcRatio = when (speedPreset.lowercase()) {
            "fast" -> 0.06f
            "slow" -> 0.14f
            else -> 0.11f
        }
        val nx = -dy / dist
        val ny = dx / dist
        val sign = if (Random.nextBoolean()) 1f else -1f
        val arc = min(110f, dist * arcRatio) * sign

        val maxX = (metrics.widthPx - 2).coerceAtLeast(2).toFloat()
        val maxY = (metrics.heightPx - 2).coerceAtLeast(2).toFloat()

        val c1x = (sx + dx * 0.30f + nx * arc).coerceIn(2f, maxX)
        val c1y = (sy + dy * 0.30f + ny * arc).coerceIn(2f, maxY)
        val c2x = (sx + dx * 0.72f + nx * arc * 0.55f).coerceIn(2f, maxX)
        val c2y = (sy + dy * 0.72f + ny * arc * 0.55f).coerceIn(2f, maxY)

        return Path().apply {
            moveTo(sx, sy)
            cubicTo(c1x, c1y, c2x, c2y, ex, ey)
        }
    }

    fun adjustedDurationMs(requestedMs: Int, speedPreset: String): Long {
        val base = requestedMs.coerceIn(120, 2500).toFloat()
        val factor = when (speedPreset.lowercase()) {
            "fast" -> 0.65f
            "slow" -> 1.35f
            else -> 1.0f
        }
        return (base * factor).toLong().coerceIn(90L, 3000L)
    }
}
