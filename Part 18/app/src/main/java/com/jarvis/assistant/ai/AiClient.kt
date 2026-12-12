package com.jarvis.assistant.ai

import android.content.Context
import android.util.Base64
import com.jarvis.assistant.util.GeminiRest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** One chat message. role is "user" or "assistant". An optional picture is sent as base64 JPEG/PNG. */
class AiMessage(
    val role: String, val text: String, val imageBase64: String? = null, val mime: String = "image/jpeg",
    val audioBase64: String? = null, val audioMime: String = "audio/wav",
    val docBase64: String? = null, val docMime: String = "application/pdf"
)

class AiResult(val text: String?, val error: String?) {
    val ok: Boolean get() = !text.isNullOrBlank()
}

/** Talks to whichever provider is active: Gemini, OpenAI (ChatGPT), Anthropic (Claude), OpenRouter or any OpenAI-compatible server. */
object AiClient {

    private val http = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(90, TimeUnit.SECONDS)
        .build()
    private val JSON = "application/json".toMediaType()

    fun toBase64(bytes: ByteArray): String = Base64.encodeToString(bytes, Base64.NO_WRAP)

    suspend fun chat(
        context: Context,
        system: String,
        messages: List<AiMessage>,
        provider: AiProvider = AiSettings.active(context),
        strong: Boolean = true
    ): AiResult = withContext(Dispatchers.IO) {
        val key = AiSettings.key(context, provider)
        if (key.isEmpty() && provider != AiProvider.CUSTOM) {
            return@withContext AiResult(null, "No " + provider.label + " API key yet. Open Settings > AI Providers and paste one.")
        }
        if (key.isNotEmpty() && !Regex("[A-Za-z0-9_\\-.:~+/=]{8,400}").matches(key)) {
            return@withContext AiResult(null, "That is not an API key (it has spaces, several lines or strange characters). Clear the box and paste only the key.")
        }
        try {
            when (provider) {
                AiProvider.GEMINI -> gemini(key, system, messages, strong)
                AiProvider.ANTHROPIC -> anthropic(context, key, system, messages)
                else -> openAiCompatible(context, provider, key, system, messages)
            }
        } catch (e: Exception) {
            AiResult(null, e.javaClass.simpleName + ": " + (e.message ?: "").take(160))
        }
    }

    // ------------------------------------------------------------------ Gemini
    private suspend fun gemini(key: String, system: String, messages: List<AiMessage>, strong: Boolean): AiResult {
        val contents = JSONArray()
        for (m in messages) {
            val parts = JSONArray()
            if (m.text.isNotBlank()) parts.put(JSONObject().put("text", m.text))
            if (m.imageBase64 != null) {
                parts.put(JSONObject().put("inlineData", JSONObject().put("mimeType", m.mime).put("data", m.imageBase64)))
            }
            if (m.audioBase64 != null) {
                parts.put(JSONObject().put("inlineData", JSONObject().put("mimeType", m.audioMime).put("data", m.audioBase64)))
            }
            if (m.docBase64 != null) {
                parts.put(JSONObject().put("inlineData", JSONObject().put("mimeType", m.docMime).put("data", m.docBase64)))
            }
            if (parts.length() == 0) continue
            contents.put(JSONObject().put("role", if (m.role == "assistant") "model" else "user").put("parts", parts))
        }
        val body = JSONObject().put("contents", contents)
        if (system.isNotBlank()) {
            body.put("systemInstruction", JSONObject().put("parts", JSONArray().put(JSONObject().put("text", system))))
        }
        val reply = GeminiRest.generate(key, body, 60_000L, strong)
        val json = reply.json
        if (json == null) return AiResult(null, reply.detail ?: reply.error ?: "Gemini failed")
        val text = GeminiRest.extractText(json)
        return if (text.isBlank()) AiResult(null, "Gemini returned an empty answer") else AiResult(text, null)
    }

    // ------------------------------------------------------------------ OpenAI / OpenRouter / custom
    private fun openAiCompatible(context: Context, provider: AiProvider, key: String, system: String, messages: List<AiMessage>): AiResult {
        val base = AiSettings.baseUrl(context, provider)
        if (base.isEmpty()) return AiResult(null, "Set the server URL for the custom provider first.")
        val model = AiSettings.model(context, provider)
        if (model.isEmpty()) return AiResult(null, "Type a model name for " + provider.label + " first.")
        if (messages.any { it.docBase64 != null }) return AiResult(null, "This provider cannot read PDF files directly. Use Gemini or Claude for PDFs, or attach the text.")
        val arr = JSONArray()
        if (system.isNotBlank()) arr.put(JSONObject().put("role", "system").put("content", system))
        for (m in messages) {
            if (m.imageBase64 != null) {
                val content = JSONArray()
                if (m.text.isNotBlank()) content.put(JSONObject().put("type", "text").put("text", m.text))
                content.put(
                    JSONObject().put("type", "image_url")
                        .put("image_url", JSONObject().put("url", "data:" + m.mime + ";base64," + m.imageBase64))
                )
                arr.put(JSONObject().put("role", m.role).put("content", content))
            } else {
                arr.put(JSONObject().put("role", m.role).put("content", m.text))
            }
        }
        val body = JSONObject().put("model", model).put("messages", arr)
        val builder = Request.Builder().url(base + "chat/completions").post(body.toString().toRequestBody(JSON))
        if (key.isNotEmpty()) builder.header("Authorization", "Bearer $key")
        if (provider == AiProvider.OPENROUTER) {
            builder.header("HTTP-Referer", "https://github.com/tajim879/JARVIS-Voice-Assistant").header("X-Title", "JARVIS")
        }
        http.newCall(builder.build()).execute().use { r ->
            val raw = r.body?.string().orEmpty()
            if (!r.isSuccessful) return AiResult(null, "HTTP " + r.code + ": " + errorText(raw))
            val text = JSONObject(raw).optJSONArray("choices")?.optJSONObject(0)
                ?.optJSONObject("message")?.optString("content", "").orEmpty().trim()
            return if (text.isBlank()) AiResult(null, "The model returned an empty answer") else AiResult(text, null)
        }
    }

    // ------------------------------------------------------------------ Claude
    private fun anthropic(context: Context, key: String, system: String, messages: List<AiMessage>): AiResult {
        val model = AiSettings.model(context, AiProvider.ANTHROPIC)
        val arr = JSONArray()
        for (m in messages) {
            val content = JSONArray()
            if (m.imageBase64 != null) {
                content.put(
                    JSONObject().put("type", "image").put(
                        "source", JSONObject().put("type", "base64").put("media_type", m.mime).put("data", m.imageBase64)
                    )
                )
            }
            if (m.docBase64 != null) {
                content.put(JSONObject().put("type", "document").put("source", JSONObject().put("type", "base64").put("media_type", m.docMime).put("data", m.docBase64)))
            }
            if (m.text.isNotBlank()) content.put(JSONObject().put("type", "text").put("text", m.text))
            if (content.length() == 0) continue
            arr.put(JSONObject().put("role", m.role).put("content", content))
        }
        val body = JSONObject().put("model", model).put("max_tokens", 4096).put("messages", arr)
        if (system.isNotBlank()) body.put("system", system)
        val request = Request.Builder()
            .url(AiSettings.baseUrl(context, AiProvider.ANTHROPIC) + "messages")
            .header("x-api-key", key)
            .header("anthropic-version", "2023-06-01")
            .post(body.toString().toRequestBody(JSON))
            .build()
        http.newCall(request).execute().use { r ->
            val raw = r.body?.string().orEmpty()
            if (!r.isSuccessful) return AiResult(null, "HTTP " + r.code + ": " + errorText(raw))
            val blocks = JSONObject(raw).optJSONArray("content") ?: return AiResult(null, "Empty answer")
            val sb = StringBuilder()
            for (i in 0 until blocks.length()) {
                val b = blocks.optJSONObject(i) ?: continue
                if (b.optString("type") == "text") sb.append(b.optString("text"))
            }
            val text = sb.toString().trim()
            return if (text.isBlank()) AiResult(null, "The model returned an empty answer") else AiResult(text, null)
        }
    }

    private fun errorText(raw: String): String = try {
        val o = JSONObject(raw)
        val e = o.opt("error")
        when (e) {
            is JSONObject -> e.optString("message", raw)
            is String -> e
            else -> raw
        }.take(200)
    } catch (e: Exception) {
        raw.take(200)
    }

    /** Quick key check used by the settings screen. */
    suspend fun test(context: Context, provider: AiProvider): AiResult =
        chat(context, "", listOf(AiMessage("user", "Reply with the single word: ready")), provider, strong = false)
}
