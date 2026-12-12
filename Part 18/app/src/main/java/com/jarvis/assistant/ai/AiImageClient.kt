package com.jarvis.assistant.ai

import android.content.Context
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** Draws and edits pictures with the provider chosen in Settings > AI Providers (Gemini, ChatGPT or OpenRouter; Claude cannot make images). */
object AiImageClient {
    class Out(val bytes: ByteArray?, val error: String?) { val ok get() = bytes != null }

    private val http = OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS).readTimeout(150, TimeUnit.SECONDS).writeTimeout(60, TimeUnit.SECONDS).build()
    private val JSON = "application/json".toMediaType()

    fun supported(context: Context, provider: AiProvider = AiSettings.active(context)): Boolean =
        provider != AiProvider.ANTHROPIC && AiSettings.imageModel(context, provider).isNotEmpty()

    /** [input] = a picture to edit (null = draw a new picture from [prompt]). */
    suspend fun generate(context: Context, prompt: String, input: ByteArray?, inputMime: String = "image/jpeg", provider: AiProvider = AiSettings.active(context)): Out =
        withContext(Dispatchers.IO) {
            if (provider == AiProvider.ANTHROPIC) return@withContext Out(null, "Claude cannot make pictures. Open Settings > AI Providers and choose Gemini, ChatGPT or OpenRouter.")
            val key = AiSettings.key(context, provider)
            if (key.isEmpty() && provider != AiProvider.CUSTOM) return@withContext Out(null, "No " + provider.label + " API key yet (Settings > AI Providers).")
            val model = AiSettings.imageModel(context, provider)
            if (model.isEmpty()) return@withContext Out(null, "Type an image model for " + provider.label + " in Settings > AI Providers.")
            try {
                when (provider) {
                    AiProvider.GEMINI -> gemini(context, key, model, prompt, input, inputMime)
                    AiProvider.OPENAI -> openAi(context, key, model, prompt, input, inputMime)
                    else -> viaChat(context, provider, key, model, prompt, input, inputMime)
                }
            } catch (e: Exception) { Out(null, e.javaClass.simpleName + ": " + (e.message ?: "").take(160)) }
        }

    private fun err(raw: String): String = try {
        val e = JSONObject(raw).opt("error")
        (if (e is JSONObject) e.optString("message") else e?.toString() ?: raw).take(220)
    } catch (e: Exception) { raw.take(220) }

    private fun gemini(c: Context, key: String, model: String, prompt: String, input: ByteArray?, mime: String): Out {
        val parts = JSONArray().put(JSONObject().put("text", prompt))
        if (input != null) parts.put(JSONObject().put("inlineData", JSONObject().put("mimeType", mime).put("data", Base64.encodeToString(input, Base64.NO_WRAP))))
        val body = JSONObject().put("contents", JSONArray().put(JSONObject().put("role", "user").put("parts", parts)))
            .put("generationConfig", JSONObject().put("responseModalities", JSONArray().put("TEXT").put("IMAGE")))
        val req = Request.Builder().url(AiSettings.baseUrl(c, AiProvider.GEMINI) + "models/$model:generateContent").header("x-goog-api-key", key)
            .post(body.toString().toRequestBody(JSON)).build()
        http.newCall(req).execute().use { r ->
            val raw = r.body?.string().orEmpty()
            if (!r.isSuccessful) return Out(null, "HTTP " + r.code + ": " + err(raw))
            val cands = JSONObject(raw).optJSONArray("candidates")
            val ps = cands?.optJSONObject(0)?.optJSONObject("content")?.optJSONArray("parts")
            if (ps != null) for (i in 0 until ps.length()) {
                val p = ps.getJSONObject(i)
                val d = (p.optJSONObject("inlineData") ?: p.optJSONObject("inline_data"))?.optString("data").orEmpty()
                if (d.isNotBlank()) return Out(Base64.decode(d, Base64.DEFAULT), null)
            }
            val txt = ps?.optJSONObject(0)?.optString("text").orEmpty()
            return Out(null, "The model returned no picture." + if (txt.isNotBlank()) " It said: " + txt.take(160) else "")
        }
    }

    private fun openAi(c: Context, key: String, model: String, prompt: String, input: ByteArray?, mime: String): Out {
        val base = AiSettings.baseUrl(c, AiProvider.OPENAI)
        val req = if (input == null) {
            val body = JSONObject().put("model", model).put("prompt", prompt).put("n", 1).put("size", "1024x1024")
            if (model.startsWith("dall-e")) body.put("response_format", "b64_json")
            Request.Builder().url(base + "images/generations").header("Authorization", "Bearer $key").post(body.toString().toRequestBody(JSON)).build()
        } else {
            val ext = if (mime.contains("png")) "png" else "jpg"
            val mp = MultipartBody.Builder().setType(MultipartBody.FORM).addFormDataPart("model", model).addFormDataPart("prompt", prompt)
                .addFormDataPart("image", "image.$ext", input.toRequestBody(mime.toMediaType())).build()
            Request.Builder().url(base + "images/edits").header("Authorization", "Bearer $key").post(mp).build()
        }
        http.newCall(req).execute().use { r ->
            val raw = r.body?.string().orEmpty()
            if (!r.isSuccessful) return Out(null, "HTTP " + r.code + ": " + err(raw))
            val d = JSONObject(raw).optJSONArray("data")?.optJSONObject(0)
            val b64 = d?.optString("b64_json").orEmpty()
            if (b64.isNotBlank()) return Out(Base64.decode(b64, Base64.DEFAULT), null)
            val url = d?.optString("url").orEmpty()
            if (url.startsWith("http")) http.newCall(Request.Builder().url(url).build()).execute().use { g -> g.body?.bytes()?.let { return Out(it, null) } }
            return Out(null, "The model returned no picture.")
        }
    }

    /** OpenRouter and OpenAI-compatible servers: a normal chat request that asks for image output. */
    private fun viaChat(c: Context, provider: AiProvider, key: String, model: String, prompt: String, input: ByteArray?, mime: String): Out {
        val base = AiSettings.baseUrl(c, provider)
        if (base.isEmpty()) return Out(null, "Set the server URL first.")
        val content = JSONArray().put(JSONObject().put("type", "text").put("text", prompt))
        if (input != null) content.put(JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:$mime;base64," + Base64.encodeToString(input, Base64.NO_WRAP))))
        val body = JSONObject().put("model", model).put("modalities", JSONArray().put("image").put("text"))
            .put("messages", JSONArray().put(JSONObject().put("role", "user").put("content", content)))
        val b = Request.Builder().url(base + "chat/completions").post(body.toString().toRequestBody(JSON))
        if (key.isNotEmpty()) b.header("Authorization", "Bearer $key")
        http.newCall(b.build()).execute().use { r ->
            val raw = r.body?.string().orEmpty()
            if (!r.isSuccessful) return Out(null, "HTTP " + r.code + ": " + err(raw))
            val imgs = JSONObject(raw).optJSONArray("choices")?.optJSONObject(0)?.optJSONObject("message")?.optJSONArray("images")
            val url = imgs?.optJSONObject(0)?.optJSONObject("image_url")?.optString("url").orEmpty()
            if (url.startsWith("data:") && url.contains("base64,")) return Out(Base64.decode(url.substringAfter("base64,"), Base64.DEFAULT), null)
            return Out(null, "The model returned no picture. Choose an image-capable model in Settings > AI Providers.")
        }
    }
}
