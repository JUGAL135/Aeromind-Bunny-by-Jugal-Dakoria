package com.aeromind.app.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

data class ToneStyle(
    val key: String,
    val label: String,
    val primaryHex: String,
    val glowHex: String,
    val pulseSpeedMs: Long,
    val cursorSpeed: String,
    val waveformEnergy: Float
)

data class SharedProtocolConfig(
    val model: String,
    val websocketEndpoint: String,
    val voiceName: String,
    val inputSampleRateHz: Int,
    val outputSampleRateHz: Int,
    val maxFrameWidthPx: Int,
    val jpegQuality: Int,
    val captureFps: Double,
    val toolsArray: JSONArray,
    val systemPrompt: String,
    val tones: Map<String, ToneStyle>
)

/**
 * Loads the single-source-of-truth protocol.json, tone_palette.json, and system_prompt.md
 * bundled from ../../shared into APK assets.
 */
object SharedProtocolLoader {

    fun load(context: Context): SharedProtocolConfig {
        val assets = context.assets
        val protocolJson = JSONObject(assets.open("protocol.json").bufferedReader().use { it.readText() })
        val paletteJson = JSONObject(assets.open("tone_palette.json").bufferedReader().use { it.readText() })
        val systemPrompt = assets.open("system_prompt.md").bufferedReader().use { it.readText() }.trim()

        val liveApi = protocolJson.getJSONObject("live_api")
        val audioIn = liveApi.getJSONObject("audio_input")
        val audioOut = liveApi.getJSONObject("audio_output")
        val videoIn = liveApi.getJSONObject("video_input")

        val tonesObj = paletteJson.getJSONObject("tones")
        val toneMap = mutableMapOf<String, ToneStyle>()
        val keys = tonesObj.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val item = tonesObj.getJSONObject(k)
            toneMap[k] = ToneStyle(
                key = k,
                label = item.optString("label", k),
                primaryHex = item.optString("primary_hex", "#3B82F6"),
                glowHex = item.optString("glow_hex", "#60A5FA"),
                pulseSpeedMs = item.optLong("pulse_speed_ms", 2000L),
                cursorSpeed = item.optString("cursor_speed", "balanced"),
                waveformEnergy = item.optDouble("waveform_energy", 0.5).toFloat()
            )
        }

        return SharedProtocolConfig(
            model = liveApi.optString("model", "gemini-4-live"),
            websocketEndpoint = liveApi.optString(
                "websocket_endpoint",
                "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
            ),
            voiceName = liveApi.optString("voice_name", "Kore"),
            inputSampleRateHz = audioIn.optInt("sample_rate_hz", 16000),
            outputSampleRateHz = audioOut.optInt("sample_rate_hz", 24000),
            maxFrameWidthPx = videoIn.optInt("max_width_px", 1280),
            jpegQuality = videoIn.optInt("jpeg_quality", 70),
            captureFps = videoIn.optDouble("fps", 1.0),
            toolsArray = protocolJson.getJSONArray("tools"),
            systemPrompt = systemPrompt,
            tones = toneMap
        )
    }
}
