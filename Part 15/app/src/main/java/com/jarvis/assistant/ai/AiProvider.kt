package com.jarvis.assistant.ai

import android.content.Context

/**
 * Part 12: JARVIS is no longer tied to Gemini. Any of these providers can power chat, math,
 * web research, the setup helper and the PC "ask Jarvis" feature.
 * (The real-time voice conversation still uses Gemini Live, so a Gemini key is needed only for that.)
 */
enum class AiProvider(
    val id: String,
    val label: String,
    val defaultModel: String,
    val defaultBaseUrl: String,
    val keyHint: String
) {
    GEMINI("gemini", "Google Gemini", "gemini-flash-latest", "https://generativelanguage.googleapis.com/v1beta/", "AIza..."),
    OPENAI("openai", "ChatGPT (OpenAI)", "gpt-4o-mini", "https://api.openai.com/v1/", "sk-..."),
    ANTHROPIC("anthropic", "Claude (Anthropic)", "claude-sonnet-5-5", "https://api.anthropic.com/v1/", "sk-ant-..."),
    OPENROUTER("openrouter", "OpenRouter (any model)", "openai/gpt-4o-mini", "https://openrouter.ai/api/v1/", "sk-or-..."),
    CUSTOM("custom", "Custom (OpenAI-compatible)", "", "", "key (Groq, DeepSeek, Mistral, Ollama ...)");

    companion object {
        fun fromId(id: String?): AiProvider = values().firstOrNull { it.id == id } ?: GEMINI
    }
}

/** Saved provider settings (one key / model / base URL per provider, plus the active one). */
object AiSettings {
    private const val PREFS = "jarvis_ai_providers"

    private fun p(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun active(context: Context): AiProvider = AiProvider.fromId(p(context).getString("active", null))

    fun setActive(context: Context, provider: AiProvider) {
        p(context).edit().putString("active", provider.id).apply()
    }

    fun key(context: Context, provider: AiProvider): String {
        // Part 15: keys are stored encrypted. Keys saved by older versions are moved over once.
        var own = SecureStore.get(context, "key_" + provider.id).trim()
        if (own.isEmpty()) {
            val old = p(context).getString("key_" + provider.id, "")?.trim().orEmpty()
            if (old.isNotEmpty()) { SecureStore.put(context, "key_" + provider.id, old); p(context).edit().remove("key_" + provider.id).apply(); own = old }
        }
        if (own.isNotEmpty() || provider != AiProvider.GEMINI) return own
        // The Gemini key that older versions saved in Settings still works.
        return try {
            com.jarvis.assistant.JarvisApp.instance.preferences.apiKey
        } catch (e: Exception) {
            ""
        }
    }

    fun setKey(context: Context, provider: AiProvider, key: String) {
        SecureStore.put(context, "key_" + provider.id, key.trim())
        if (provider == AiProvider.GEMINI) {
            try { com.jarvis.assistant.JarvisApp.instance.preferences.apiKey = key.trim() } catch (e: Exception) {}
        }
    }

    fun model(context: Context, provider: AiProvider): String =
        p(context).getString("model_" + provider.id, "")?.trim().orEmpty().ifEmpty { provider.defaultModel }

    fun setModel(context: Context, provider: AiProvider, model: String) {
        p(context).edit().putString("model_" + provider.id, model.trim()).apply()
    }

    fun baseUrl(context: Context, provider: AiProvider): String {
        val s = p(context).getString("url_" + provider.id, "")?.trim().orEmpty().ifEmpty { provider.defaultBaseUrl }
        return if (s.isNotEmpty() && !s.endsWith("/")) "$s/" else s
    }

    fun setBaseUrl(context: Context, provider: AiProvider, url: String) {
        p(context).edit().putString("url_" + provider.id, url.trim()).apply()
    }

    /** True when the active provider has everything it needs. */
    fun isReady(context: Context): Boolean {
        val prov = active(context)
        if (key(context, prov).isEmpty() && prov != AiProvider.CUSTOM) return false
        return prov != AiProvider.CUSTOM || baseUrl(context, prov).isNotEmpty()
    }
}
