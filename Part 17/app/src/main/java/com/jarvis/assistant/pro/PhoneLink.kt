package com.jarvis.assistant.pro

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Phone Link: talks to the JARVIS PC Agent over the local Wi-Fi network.
 * The agent uses HTTPS with a self-signed certificate; this client trusts ONLY the certificate whose
 * SHA-256 fingerprint was pasted during pairing (so nobody else on the network can pretend to be your PC),
 * and every request carries the secret token.
 */
object PhoneLink {

    private const val PREFS = "jarvis_phonelink"

    class Reply(val ok: Boolean, val text: String)

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun host(context: Context): String = prefs(context).getString("host", "") ?: ""
    fun token(context: Context): String = prefs(context).getString("token", "") ?: ""
    fun fingerprint(context: Context): String = prefs(context).getString("fp", "") ?: ""

    fun code(context: Context): String = prefs(context).getString("code", "") ?: ""

    private const val DISCOVERY_PORT = 8766

    private fun hmacHex(key: String, data: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key.toByteArray(), "HmacSHA256"))
        return mac.doFinal(data.toByteArray()).joinToString("") { "%02x".format(it) }
    }

    class Found(val host: String, val port: Int, val fp: String, val name: String)

    /** Broadcasts on the Wi-Fi and returns the PC whose answer proves it knows this 6-digit code. */
    private fun discover(code: String, waitMs: Int = 2500): Found? {
        val nonce = java.lang.Long.toHexString(SecureRandom().nextLong()) + java.lang.Long.toHexString(System.nanoTime())
        val data = ("JARVIS_DISCOVER|" + nonce).toByteArray()
        DatagramSocket().use { sock ->
            sock.broadcast = true
            sock.soTimeout = 500
            try { sock.send(DatagramPacket(data, data.size, InetAddress.getByName("255.255.255.255"), DISCOVERY_PORT)) } catch (e: Exception) {}
            val end = System.currentTimeMillis() + waitMs
            var resent = false
            val buf = ByteArray(2048)
            while (System.currentTimeMillis() < end) {
                if (!resent && System.currentTimeMillis() > end - waitMs / 2) {
                    resent = true
                    try { sock.send(DatagramPacket(data, data.size, InetAddress.getByName("255.255.255.255"), DISCOVERY_PORT)) } catch (e: Exception) {}
                }
                try {
                    val pkt = DatagramPacket(buf, buf.size)
                    sock.receive(pkt)
                    val o = JSONObject(String(pkt.data, 0, pkt.length))
                    val fp = o.optString("fp", "")
                    if (fp.length == 64 && o.optString("proof", "") == hmacHex(code, fp + nonce)) {
                        return Found(pkt.address.hostAddress ?: continue, o.optInt("port", 8765), fp, o.optString("name", "PC"))
                    }
                } catch (e: java.net.SocketTimeoutException) {
                } catch (e: Exception) {
                }
            }
        }
        return null
    }

    /** Settings > PC Control: type the 6 digits shown on the PC. Returns an error text or null on success. */
    suspend fun pairWithCode(context: Context, rawCode: String): String? = withContext(Dispatchers.IO) {
        val code = rawCode.filter { it.isDigit() }
        if (code.length != 6) return@withContext "Type the 6 digits shown in the JARVIS PC window."
        val found = discover(code, 3500)
            ?: return@withContext "No PC answered with this code. Check: agent is running, same Wi-Fi, code is correct " +
                "(some routers block device-to-device traffic: turn off 'AP isolation')."
        try {
            val client = pinnedClient(found.fp)
            val req = Request.Builder().url("https://" + found.host + ":" + found.port + "/pair")
                .post(JSONObject().put("code", code).toString().toRequestBody("application/json".toMediaType())).build()
            client.newCall(req).execute().use { r ->
                val o = JSONObject(r.body?.string().orEmpty())
                if (!r.isSuccessful || !o.optBoolean("ok")) return@withContext o.optString("error", "The PC refused the code")
                save(context, found.host + ":" + found.port, o.getString("token"), found.fp)
                prefs(context).edit().putString("code", code).putString("pcname", found.name).apply()
            }
            null
        } catch (e: Exception) {
            "Pairing failed: " + e.javaClass.simpleName + " " + (e.message ?: "").take(80)
        }
    }

    fun pcName(context: Context): String = prefs(context).getString("pcname", "") ?: ""

    /** The PC got a new IP address (router restarted)? Find it again with the saved code. */
    suspend fun rediscover(context: Context): Boolean = withContext(Dispatchers.IO) {
        val code = code(context)
        if (code.length != 6) return@withContext false
        val found = discover(code, 3000) ?: return@withContext false
        if (!found.fp.equals(fingerprint(context), ignoreCase = true)) return@withContext false
        prefs(context).edit().putString("host", found.host + ":" + found.port).apply()
        true
    }

    fun isConfigured(context: Context): Boolean =
        host(context).isNotBlank() && token(context).isNotBlank() && fingerprint(context).isNotBlank()

    fun save(context: Context, host: String, token: String, fingerprint: String) {
        prefs(context).edit()
            .putString("host", host.trim())
            .putString("token", token.trim())
            .putString("fp", fingerprint.trim().replace(":", "").lowercase())
            .apply()
    }

    fun clear(context: Context) {
        prefs(context).edit().clear().apply()
    }

    /** Pairing code printed by the PC agent: host:port|token|sha256fingerprint. Returns an error text or null. */
    fun applyPairingCode(context: Context, code: String): String? {
        val parts = code.trim().split("|")
        if (parts.size != 3 || !parts[0].contains(":") || parts[1].length < 12 || parts[2].replace(":", "").length != 64) {
            return "That is not a valid pairing code. Copy the whole line that the PC agent prints."
        }
        save(context, parts[0], parts[1], parts[2])
        return null
    }

    private fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    private fun pinnedClient(fingerprintHex: String): OkHttpClient {
        val trust = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}

            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                val actual = if (chain.isNotEmpty()) sha256Hex(chain[0].encoded) else ""
                if (!actual.equals(fingerprintHex, ignoreCase = true)) {
                    throw CertificateException("This is not the paired PC (certificate fingerprint differs).")
                }
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        val ssl = SSLContext.getInstance("TLS")
        ssl.init(null, arrayOf<TrustManager>(trust), SecureRandom())
        return OkHttpClient.Builder()
            .sslSocketFactory(ssl.socketFactory, trust)
            .hostnameVerifier { _, _ -> true }
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .build()
    }

    private suspend fun callInternal(context: Context, path: String, body: JSONObject?, timeoutSec: Long, retry: Boolean): Reply =
        withContext(Dispatchers.IO) {
            if (retry && path !in setOf("/poll", "/state", "/notify", "/reply", "/ping", "/info")) com.jarvis.assistant.ai.ActivityLog.add(context, "PC: " + path)
            if (!isConfigured(context)) {
                return@withContext Reply(
                    false,
                    "Phone Link is not set up. Run the JARVIS PC Agent on the PC, then open Settings > PC Control and type the 6-digit code shown on the PC."
                )
            }
            try {
                val client = pinnedClient(fingerprint(context)).newBuilder()
                    .callTimeout(timeoutSec, TimeUnit.SECONDS).build()
                val builder = Request.Builder()
                    .url("https://" + host(context).trim() + path)
                    .header("X-Jarvis-Token", token(context))
                val request = if (body != null) {
                    builder.post(body.toString().toRequestBody("application/json".toMediaType())).build()
                } else {
                    builder.get().build()
                }
                client.newCall(request).execute().use { response ->
                    val text = response.body?.string().orEmpty()
                    if (response.isSuccessful) Reply(true, text)
                    else Reply(false, "PC answered HTTP " + response.code + ": " + text.take(200))
                }
            } catch (e: Exception) {
                if (retry && (e is java.io.IOException) && rediscover(context)) {
                    return@withContext callInternal(context, path, body, timeoutSec, false)
                }
                Reply(
                    false,
                    "Cannot reach the PC (" + e.javaClass.simpleName + "). Is the JARVIS PC Agent running, " +
                        "and are the phone and PC on the same Wi-Fi?"
                )
            }
        }

    suspend fun call(context: Context, path: String, body: JSONObject?, timeoutSec: Long = 40L): Reply =
        callInternal(context, path, body, timeoutSec, true)
}
