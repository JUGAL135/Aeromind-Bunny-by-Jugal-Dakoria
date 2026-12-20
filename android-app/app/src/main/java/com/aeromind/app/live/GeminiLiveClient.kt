package com.aeromind.app.live

import android.content.Context
import android.util.Base64
import android.util.Log
import com.aeromind.app.AeroMindSessionController
import com.aeromind.app.control.AeroAccessibilityService
import com.aeromind.app.data.SharedProtocolConfig
import com.aeromind.app.safety.SafetyGuard
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * OkHttp WebSocket client for the Gemini Multimodal Live API (v1beta BidiGenerateContent).
 * Uses shared/protocol.json, shared/system_prompt.md, and shared/tone_palette.json.
 */
class GeminiLiveClient(
    private val context: Context,
    private val apiKey: String,
    private val protocol: SharedProtocolConfig,
    private val onAudioOutput: (ByteArray) -> Unit,
    private val onBargeIn: () -> Unit
) {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val client = OkHttpClient.Builder()
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(25, TimeUnit.SECONDS)
        .build()

    private val connected = AtomicBoolean(false)
    private val toolChannel = Channel<JSONObject>(Channel.UNLIMITED)

    private var webSocket: WebSocket? = null
    private var toolWorkerJob: Job? = null
    private var activeToolJob: Job? = null

    fun connect() {
        if (apiKey.isBlank()) {
            AeroMindSessionController.setError("GEMINI_API_KEY is empty")
            return
        }
        if (webSocket != null) return

        SafetyGuard.resetForSession()
        AeroMindSessionController.setStatus("Connecting to ${protocol.model}...")

        startToolWorker()

        val request = Request.Builder()
            .url(protocol.websocketEndpoint)
            .addHeader("x-goog-api-key", apiKey)
            .build()

        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                connected.set(true)
                sendSetupMessage(webSocket)
                AeroMindSessionController.setSessionActive(true)
                AeroMindSessionController.updateTone("calm", "Listening — speak or type")
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleServerPayload(text)
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                handleServerPayload(bytes.utf8())
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                Log.i(TAG, "WebSocket closing ($code): $reason")
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                connected.set(false)
                this@GeminiLiveClient.webSocket = null
                AeroMindSessionController.setSessionActive(false)
                if (code != 1000) {
                    AeroMindSessionController.setError("Session closed ($code)")
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                connected.set(false)
                this@GeminiLiveClient.webSocket = null
                AeroMindSessionController.setSessionActive(false)
                val safeMsg = (t.message ?: "Live WebSocket error")
                    .replace(Regex("([?&](?:key|api_key)=)[^&\\s]+", RegexOption.IGNORE_CASE), "$1[REDACTED]")
                AeroMindSessionController.setError(safeMsg)
                Log.e(TAG, "WebSocket failure: $safeMsg")
            }
        })
    }

    fun sendAudioChunk(pcm16Bytes: ByteArray) {
        if (!connected.get() || pcm16Bytes.isEmpty()) return
        val b64 = Base64.encodeToString(pcm16Bytes, Base64.NO_WRAP)
        val payload = JSONObject().put(
            "realtimeInput",
            JSONObject().put(
                "audio",
                JSONObject()
                    .put("mimeType", "audio/pcm;rate=${protocol.inputSampleRateHz}")
                    .put("data", b64)
            )
        )
        webSocket?.send(payload.toString())
    }

    fun sendVideoFrame(jpegBytes: ByteArray) {
        if (!connected.get() || jpegBytes.isEmpty()) return
        val b64 = Base64.encodeToString(jpegBytes, Base64.NO_WRAP)
        val payload = JSONObject().put(
            "realtimeInput",
            JSONObject().put(
                "video",
                JSONObject()
                    .put("mimeType", "image/jpeg")
                    .put("data", b64)
            )
        )
        webSocket?.send(payload.toString())
    }

    fun sendTextTurn(text: String) {
        if (!connected.get() || text.isBlank()) return
        val payload = JSONObject().put(
            "clientContent",
            JSONObject()
                .put(
                    "turns",
                    JSONArray().put(
                        JSONObject()
                            .put("role", "user")
                            .put("parts", JSONArray().put(JSONObject().put("text", text)))
                    )
                )
                .put("turnComplete", true)
        )
        webSocket?.send(payload.toString())
    }

    fun cancelActiveTools() {
        onBargeIn()
        activeToolJob?.cancel()
        while (toolChannel.tryReceive().isSuccess) {
            // drain queued tool calls
        }
    }

    fun disconnect() {
        connected.set(false)
        cancelActiveTools()
        toolWorkerJob?.cancel()
        toolWorkerJob = null
        runCatching { webSocket?.close(1000, "Client disconnect") }
        webSocket = null
        AeroMindSessionController.setSessionActive(false)
        scope.cancel()
    }

    private fun sendSetupMessage(ws: WebSocket) {
        val modelPath = if (protocol.model.startsWith("models/")) {
            protocol.model
        } else {
            "models/${protocol.model}"
        }

        val declarations = JSONArray()
        for (i in 0 until protocol.toolsArray.length()) {
            val rawTool = protocol.toolsArray.getJSONObject(i)
            val toolCopy = JSONObject(rawTool.toString())
            val toolName = toolCopy.optString("name")
            val behavior = if (toolName == "update_tone_state" || toolName == "draw_annotation") {
                "NON_BLOCKING"
            } else {
                "BLOCKING"
            }
            toolCopy.put("behavior", behavior)
            declarations.put(toolCopy)
        }

        val setupObj = JSONObject()
            .put("model", modelPath)
            .put(
                "generationConfig",
                JSONObject()
                    .put("responseModalities", JSONArray().put("AUDIO"))
                    .put("mediaResolution", "MEDIA_RESOLUTION_HIGH")
                    .put("thinkingConfig", JSONObject().put("thinkingLevel", "minimal"))
                    .put(
                        "speechConfig",
                        JSONObject().put(
                            "voiceConfig",
                            JSONObject().put(
                                "prebuiltVoiceConfig",
                                JSONObject().put("voiceName", protocol.voiceName)
                            )
                        )
                    )
            )
            .put(
                "systemInstruction",
                JSONObject().put(
                    "parts",
                    JSONArray().put(JSONObject().put("text", protocol.systemPrompt))
                )
            )
            .put(
                "tools",
                JSONArray().put(JSONObject().put("functionDeclarations", declarations))
            )
            .put("inputAudioTranscription", JSONObject())
            .put("outputAudioTranscription", JSONObject())

        ws.send(JSONObject().put("setup", setupObj).toString())
    }

    private fun handleServerPayload(rawText: String) {
        val msg = runCatching { JSONObject(rawText) }.getOrNull() ?: return

        val sc = msg.optJSONObject("serverContent")
        if (sc != null) {
            if (sc.optBoolean("interrupted", false)) {
                cancelActiveTools()
                AeroMindSessionController.setStatus("Interrupted — listening")
            }

            sc.optJSONObject("inputTranscription")?.optString("text")?.takeIf { it.isNotBlank() }?.let {
                AeroMindSessionController.setStatus("You: ${it.take(40)}")
            }

            val modelTurn = sc.optJSONObject("modelTurn")
            val parts = modelTurn?.optJSONArray("parts")
            if (parts != null) {
                for (i in 0 until parts.length()) {
                    val part = parts.optJSONObject(i) ?: continue
                    val inlineData = part.optJSONObject("inlineData") ?: continue
                    val b64 = inlineData.optString("data")
                    if (b64.isNotEmpty()) {
                        val pcm = Base64.decode(b64, Base64.DEFAULT)
                        onAudioOutput(pcm)
                    }
                }
            }
        }

        val toolCall = msg.optJSONObject("toolCall")
        val functionCalls = toolCall?.optJSONArray("functionCalls")
        if (functionCalls != null) {
            for (i in 0 until functionCalls.length()) {
                functionCalls.optJSONObject(i)?.let { fc ->
                    toolChannel.trySend(fc)
                }
            }
        }
    }

    private fun startToolWorker() {
        toolWorkerJob?.cancel()
        toolWorkerJob = scope.launch {
            for (fc in toolChannel) {
                val id = fc.optString("id")
                val name = fc.optString("name")
                val args = fc.optJSONObject("args") ?: JSONObject()

                val job = launch {
                    val result = if (SafetyGuard.isAborted.value) {
                        JSONObject().put("ok", false).put("aborted", true)
                    } else {
                        executeToolCall(name, args)
                    }
                    sendToolResponse(id, name, result)
                }
                activeToolJob = job
                runCatching { job.join() }
                activeToolJob = null
            }
        }
    }

    private suspend fun executeToolCall(name: String, args: JSONObject): JSONObject {
        val acc = AeroAccessibilityService.instance
        return when (name) {
            "open_app" -> {
                acc?.openApp(args.optString("app_name"))
                    ?: missingAccessibilityError()
            }

            "tap_or_click" -> {
                acc?.tapOrClick(
                    xNorm = args.optDouble("x_norm", 500.0).toFloat(),
                    yNorm = args.optDouble("y_norm", 500.0).toFloat(),
                    actionType = args.optString("action_type", "single")
                ) ?: missingAccessibilityError()
            }

            "swipe_or_scroll" -> {
                acc?.swipeOrScroll(
                    startX = args.optDouble("start_x", 500.0).toFloat(),
                    startY = args.optDouble("start_y", 700.0).toFloat(),
                    endX = args.optDouble("end_x", 500.0).toFloat(),
                    endY = args.optDouble("end_y", 250.0).toFloat(),
                    durationMs = args.optInt("duration_ms", 350)
                ) ?: missingAccessibilityError()
            }

            "type_text" -> {
                if (acc == null) {
                    missingAccessibilityError()
                } else {
                    if (args.has("x_norm") && args.has("y_norm")) {
                        acc.tapOrClick(
                            xNorm = args.optDouble("x_norm").toFloat(),
                            yNorm = args.optDouble("y_norm").toFloat(),
                            actionType = "single"
                        )
                        kotlinx.coroutines.delay(100L)
                    }
                    acc.typeText(
                        text = args.optString("text"),
                        pressEnter = args.optBoolean("press_enter", false),
                        clearFirst = args.optBoolean("clear_first", false)
                    )
                }
            }

            "system_nav" -> {
                acc?.systemNav(args.optString("action"))
                    ?: missingAccessibilityError()
            }

            "draw_annotation" -> {
                val shape = args.optString("shape", "circle")
                val x = args.optDouble("x_norm", 500.0).toFloat()
                val y = args.optDouble("y_norm", 500.0).toFloat()
                val w = args.optDouble("w_norm", 120.0).toFloat()
                val h = args.optDouble("h_norm", 120.0).toFloat()
                val label = args.optString("label", "")
                val duration = args.optInt("duration_sec", 5).coerceIn(1, 30)
                AeroMindSessionController.emitAnnotation(shape, x, y, w, h, label, duration)
                JSONObject().put("ok", true).put("drawn", shape).put("label", label)
            }

            "update_tone_state" -> {
                val tone = args.optString("tone", "calm").lowercase()
                val status = args.optString("status_text", "")
                protocol.tones[tone]?.let { style ->
                    SafetyGuard.setSpeedPreset(style.cursorSpeed)
                }
                AeroMindSessionController.updateTone(tone, status)
                JSONObject().put("ok", true).put("tone", tone)
            }

            "request_confirmation" -> {
                val summary = args.optString("action_summary", "Confirm sensitive action?")
                val approved = SafetyGuard.requestConfirmation(summary)
                JSONObject()
                    .put("approved", approved)
                    .put("action_summary", summary)
            }

            "locate_ui_element" -> {
                acc?.locateUiElement(args.optString("query"))
                    ?: missingAccessibilityError()
            }

            "read_screen_text" -> {
                acc?.readScreenText(args.optInt("max_items", 100))
                    ?: missingAccessibilityError()
            }

            "read_clipboard" -> {
                acc?.readClipboard()
                    ?: missingAccessibilityError()
            }

            "read_local_file" -> {
                JSONObject()
                    .put("ok", false)
                    .put("error", "Arbitrary local desktop file paths are not accessible on Android.")
            }

            else -> JSONObject().put("ok", false).put("error", "Unknown tool: $name")
        }
    }

    private fun missingAccessibilityError(): JSONObject =
        JSONObject()
            .put("ok", false)
            .put("error", "AeroMind AccessibilityService is not enabled.")

    private fun sendToolResponse(id: String, name: String, responseObj: JSONObject) {
        if (!connected.get()) return
        val payload = JSONObject().put(
            "toolResponse",
            JSONObject().put(
                "functionResponses",
                JSONArray().put(
                    JSONObject()
                        .put("id", id)
                        .put("name", name)
                        .put("response", responseObj)
                )
            )
        )
        webSocket?.send(payload.toString())
    }

    companion object {
        private const val TAG = "GeminiLiveClient"
    }
}
