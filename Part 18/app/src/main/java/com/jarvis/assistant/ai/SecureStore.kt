package com.jarvis.assistant.ai

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/** API keys and other secrets live in Android-Keystore-encrypted preferences. Falls back to normal preferences only if the keystore fails. */
object SecureStore {
    @Volatile private var cached: SharedPreferences? = null

    private fun prefs(c: Context): SharedPreferences {
        cached?.let { return it }
        val app = c.applicationContext
        val p = try {
            val key = MasterKey.Builder(app).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
            EncryptedSharedPreferences.create(app, "jarvis_secure", key,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV, EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM)
        } catch (e: Exception) { app.getSharedPreferences("jarvis_secure_fallback", Context.MODE_PRIVATE) }
        cached = p
        return p
    }

    fun get(c: Context, key: String): String = prefs(c).getString(key, "") ?: ""
    fun put(c: Context, key: String, value: String) { prefs(c).edit().putString(key, value).apply() }
}
