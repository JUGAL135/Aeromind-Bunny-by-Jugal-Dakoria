package com.aeromind.app

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.aeromind.app.capture.ScreenCaptureService
import com.aeromind.app.control.AeroAccessibilityService
import com.aeromind.app.data.SecureKeyStore
import com.aeromind.app.overlay.FloatingOverlayService
import com.aeromind.app.safety.SafetyGuard

class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val keyStore = SecureKeyStore(this)
        SafetyGuard.setSpeedPreset(keyStore.getSpeedPreset())

        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    background = Color(0xFF0D1117),
                    surface = Color(0xFF161B22),
                    primary = Color(0xFF2563EB),
                    secondary = Color(0xFF0D9488)
                )
            ) {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = Color(0xFF0D1117)
                ) {
                    AeroMindOnboardingScreen(keyStore = keyStore)
                }
            }
        }
    }
}

@Composable
private fun AeroMindOnboardingScreen(keyStore: SecureKeyStore) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current

    var apiKeyInput by remember { mutableStateOf(keyStore.getApiKey()) }
    var showKey by remember { mutableStateOf(false) }
    var keySavedBanner by remember { mutableStateOf(keyStore.hasApiKey()) }
    var selectedSpeed by remember { mutableStateOf(keyStore.getSpeedPreset()) }

    var hasMic by remember { mutableStateOf(checkMicPermission(context)) }
    var hasNotif by remember { mutableStateOf(checkNotifPermission(context)) }
    var hasOverlay by remember { mutableStateOf(Settings.canDrawOverlays(context)) }
    var hasAccessibility by remember { mutableStateOf(AeroAccessibilityService.isServiceEnabled()) }

    val isSessionActive by AeroMindSessionController.isSessionActive.collectAsState()
    val currentTone by AeroMindSessionController.currentTone.collectAsState()
    val statusText by AeroMindSessionController.statusText.collectAsState()
    val lastError by AeroMindSessionController.lastError.collectAsState()

    fun refreshPermissions() {
        hasMic = checkMicPermission(context)
        hasNotif = checkNotifPermission(context)
        hasOverlay = Settings.canDrawOverlays(context)
        hasAccessibility = AeroAccessibilityService.isServiceEnabled()
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                refreshPermissions()
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    val micLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        hasMic = granted
    }

    val notifLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        hasNotif = granted
    }

    val mediaProjectionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK && result.data != null) {
            if (Settings.canDrawOverlays(context)) {
                context.startService(Intent(context, FloatingOverlayService::class.java))
            }
            val serviceIntent = Intent(context, ScreenCaptureService::class.java).apply {
                putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, result.resultCode)
                putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, result.data)
            }
            ContextCompat.startForegroundService(context, serviceIntent)
        } else {
            AeroMindSessionController.setError("Screen capture permission cancelled")
        }
    }

    val toneColor = when (currentTone) {
        "excited", "brainstorming" -> Color(0xFFF59E0B)
        "rushed" -> Color(0xFFEF4444)
        "confused", "guiding" -> Color(0xFF14B8A6)
        else -> Color(0xFF3B82F6)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        Spacer(modifier = Modifier.height(6.dp))

        // Header
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column {
                Text(
                    text = "AeroMind",
                    color = Color(0xFFF8FAFC),
                    fontSize = 28.sp,
                    fontWeight = FontWeight.Bold
                )
                Text(
                    text = "BYOK Voice & Screen Computer-Use Agent",
                    color = Color(0xFF94A3B8),
                    fontSize = 13.sp
                )
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .clip(RoundedCornerShape(999.dp))
                    .background(toneColor.copy(alpha = 0.16f))
                    .border(1.dp, toneColor.copy(alpha = 0.7f), RoundedCornerShape(999.dp))
                    .padding(horizontal = 12.dp, vertical = 6.dp)
            ) {
                Box(
                    modifier = Modifier
                        .size(8.dp)
                        .clip(CircleShape)
                        .background(toneColor)
                )
                Spacer(modifier = Modifier.width(6.dp))
                Text(
                    text = if (isSessionActive) currentTone.replaceFirstChar { it.uppercase() } else "Ready",
                    color = Color(0xFFF8FAFC),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold
                )
            }
        }

        if (!lastError.isNullOrBlank()) {
            Card(
                colors = CardDefaults.cardColors(containerColor = Color(0xFF450A0A)),
                shape = RoundedCornerShape(14.dp)
            ) {
                Text(
                    text = lastError.orEmpty(),
                    color = Color(0xFFFECACA),
                    fontSize = 13.sp,
                    modifier = Modifier.padding(12.dp)
                )
            }
        }

        // 1. BYOK API Key Card
        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF161B22)),
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier
                .fillMaxWidth()
                .border(1.dp, Color(0xFF2B3340), RoundedCornerShape(12.dp))
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "1. Gemini API Key (BYOK)",
                    color = Color(0xFFF8FAFC),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold
                )
                Text(
                    text = "Stored locally via EncryptedSharedPreferences. Speaks English, Hindi & Gujarati/Gujlish.",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp
                )
                OutlinedTextField(
                    value = apiKeyInput,
                    onValueChange = {
                        apiKeyInput = it
                        keySavedBanner = false
                    },
                    label = { Text("GEMINI_API_KEY") },
                    singleLine = true,
                    visualTransformation = if (showKey) VisualTransformation.None else PasswordVisualTransformation(),
                    trailingIcon = {
                        TextButton(onClick = { showKey = !showKey }) {
                            Text(if (showKey) "Hide" else "Show", color = Color(0xFF60A5FA))
                        }
                    },
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Color(0xFF3B82F6),
                        unfocusedBorderColor = Color(0xFF334155),
                        focusedTextColor = Color(0xFFF8FAFC),
                        unfocusedTextColor = Color(0xFFF8FAFC)
                    ),
                    modifier = Modifier.fillMaxWidth()
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = if (keySavedBanner) "Key encrypted & saved" else "Enter key from Google AI Studio",
                        color = if (keySavedBanner) Color(0xFF34D399) else Color(0xFF94A3B8),
                        fontSize = 12.sp
                    )
                    Button(
                        onClick = {
                            keyStore.saveApiKey(apiKeyInput)
                            keySavedBanner = apiKeyInput.isNotBlank()
                            AeroMindSessionController.setError(null)
                        },
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2563EB))
                    ) {
                        Text("Save Key")
                    }
                }
            }
        }

        // 2. Permission Checklist
        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF161B22)),
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier
                .fillMaxWidth()
                .border(1.dp, Color(0xFF2B3340), RoundedCornerShape(12.dp))
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "2. Permissions & Safety Setup",
                    color = Color(0xFFF8FAFC),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold
                )

                PermissionRow(
                    title = "Microphone (16kHz Voice + Tone)",
                    granted = hasMic,
                    actionLabel = "Allow",
                    onAction = { micLauncher.launch(Manifest.permission.RECORD_AUDIO) }
                )

                PermissionRow(
                    title = "Foreground Notification",
                    granted = hasNotif,
                    actionLabel = "Allow",
                    onAction = {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                        }
                    }
                )

                PermissionRow(
                    title = "Floating Pill & Annotation Overlay",
                    granted = hasOverlay,
                    actionLabel = "Enable",
                    onAction = {
                        val intent = Intent(
                            Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:${context.packageName}")
                        )
                        context.startActivity(intent)
                    }
                )

                PermissionRow(
                    title = "Accessibility Gestures & Vol-Down x2 Stop",
                    granted = hasAccessibility,
                    actionLabel = "Enable",
                    onAction = {
                        context.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    }
                )
            }
        }

        // 3. Touch Physics Speed Preset
        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF161B22)),
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier
                .fillMaxWidth()
                .border(1.dp, Color(0xFF2B3340), RoundedCornerShape(12.dp))
        ) {
            Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    text = "3. Touch Physics Speed",
                    color = Color(0xFFF8FAFC),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    listOf("slow", "balanced", "fast").forEach { preset ->
                        val active = selectedSpeed == preset
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(12.dp))
                                .background(if (active) Color(0xFF2563EB) else Color(0xFF1E293B))
                                .clickable {
                                    selectedSpeed = preset
                                    keyStore.saveSpeedPreset(preset)
                                    SafetyGuard.setSpeedPreset(preset)
                                }
                                .padding(vertical = 10.dp)
                        ) {
                            Text(
                                text = preset.replaceFirstChar { it.uppercase() },
                                color = Color(0xFFF8FAFC),
                                fontSize = 13.sp,
                                fontWeight = if (active) FontWeight.Bold else FontWeight.Medium
                            )
                        }
                    }
                }
            }
        }

        // 4. Live Launch Controls
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            val ready = keyStore.hasApiKey() && hasMic && hasOverlay && hasAccessibility
            Button(
                onClick = {
                    if (isSessionActive) {
                        AeroMindSessionController.stopAll(context, "Stopped from app")
                    } else {
                        AeroMindSessionController.setError(null)
                        val mpm = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                        mediaProjectionLauncher.launch(mpm.createScreenCaptureIntent())
                    }
                },
                enabled = isSessionActive || ready,
                colors = ButtonDefaults.buttonColors(
                    containerColor = if (isSessionActive) Color(0xFFDC2626) else Color(0xFF14B8A6),
                    disabledContainerColor = Color(0xFF334155)
                ),
                shape = RoundedCornerShape(16.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(54.dp)
            ) {
                Text(
                    text = if (isSessionActive) "STOP AeroMind (or Vol-Down x2)" else "Start Live Screen & Voice Agent",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color(0xFFF8FAFC)
                )
            }

            if (hasOverlay) {
                OutlinedButton(
                    onClick = {
                        context.startService(Intent(context, FloatingOverlayService::class.java))
                        AeroMindSessionController.updateTone("guiding", "Overlay preview active")
                        AeroMindSessionController.emitAnnotation(
                            shape = "circle",
                            xNorm = 500f,
                            yNorm = 480f,
                            wNorm = 240f,
                            hNorm = 160f,
                            label = "AeroMind Highlight Preview",
                            durationSec = 4
                        )
                    },
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text("Preview Floating Pill & Overlay", color = Color(0xFF60A5FA))
                }
            }

            Text(
                text = "Status: $statusText  •  Emergency Stop: Double-press Volume Down",
                color = Color(0xFF94A3B8),
                fontSize = 12.sp
            )
        }
    }
}

@Composable
private fun PermissionRow(
    title: String,
    granted: Boolean,
    actionLabel: String,
    onAction: () -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(Color(0xFF0F172A))
            .padding(horizontal = 12.dp, vertical = 10.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(text = title, color = Color(0xFFE2E8F0), fontSize = 13.sp, fontWeight = FontWeight.Medium)
            Text(
                text = if (granted) "Granted" else "Action needed",
                color = if (granted) Color(0xFF34D399) else Color(0xFFFBBF24),
                fontSize = 11.sp
            )
        }
        if (!granted) {
            Button(
                onClick = onAction,
                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2563EB)),
                shape = RoundedCornerShape(10.dp)
            ) {
                Text(actionLabel, fontSize = 12.sp)
            }
        }
    }
}

private fun checkMicPermission(context: Context): Boolean =
    ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

private fun checkNotifPermission(context: Context): Boolean =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
    } else {
        true
    }
