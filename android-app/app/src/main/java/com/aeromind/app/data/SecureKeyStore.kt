package com.aeromind.app.data

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * Stores the user's BYOK GEMINI_API_KEY and local preferences inside Android Keystore-backed
 * EncryptedSharedPreferences. Keys never leave the device except over TLS to Google's API.
 */
class SecureKeyStore(context: Context) {

    private val prefs: SharedPreferences by lazy {
        @Suppress("DEPRECATION")
        val masterKey = MasterKey.Builder(context.applicationContext)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()

        @Suppress("DEPRECATION")
        EncryptedSharedPreferences.create(
            context.applicationContext,
            PREFS_FILE,
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
        )
    }

    fun getApiKey(): String = prefs.getString(KEY_GEMINI_API, "")?.trim().orEmpty()

    fun saveApiKey(apiKey: String) {
        prefs.edit().putString(KEY_GEMINI_API, apiKey.trim()).apply()
    }

    fun hasApiKey(): Boolean = getApiKey().isNotBlank()

    fun getSpeedPreset(): String = prefs.getString(KEY_SPEED_PRESET, "balanced") ?: "balanced"

    fun saveSpeedPreset(preset: String) {
        val normalized = when (preset.lowercase()) {
            "slow", "balanced", "fast" -> preset.lowercase()
            else -> "balanced"
        }
        prefs.edit().putString(KEY_SPEED_PRESET, normalized).apply()
    }

    companion object {
        private const val PREFS_FILE = "aeromind_secure_prefs"
        private const val KEY_GEMINI_API = "gemini_api_key"
        private const val KEY_SPEED_PRESET = "speed_preset"
    }
}
