package com.jarvis.assistant.ai

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** Weather for any city from open-meteo.com (no key). */
object WeatherTool {
    private val http = OkHttpClient.Builder().connectTimeout(8, TimeUnit.SECONDS).readTimeout(12, TimeUnit.SECONDS).build()

    private fun fetch(url: String): String? = try { http.newCall(Request.Builder().url(url).build()).execute().use { if (it.isSuccessful) it.body?.string() else null } } catch (e: Exception) { null }

    private fun describe(code: Int): String = when (code) {
        0 -> "clear sky"; 1, 2 -> "mostly clear"; 3 -> "cloudy"; 45, 48 -> "fog"; in 51..57 -> "drizzle"; in 61..67 -> "rain"
        in 71..77 -> "snow"; in 80..82 -> "rain showers"; in 85..86 -> "snow showers"; 95 -> "thunderstorm"; 96, 99 -> "thunderstorm with hail"; else -> "unsettled"
    }

    suspend fun get(city: String): String = withContext(Dispatchers.IO) {
        val geo = fetch("https://geocoding-api.open-meteo.com/v1/search?count=1&name=" + URLEncoder.encode(city.trim(), "UTF-8"))
            ?: return@withContext "Could not reach the weather service (internet?)."
        val place = JSONObject(geo).optJSONArray("results")?.optJSONObject(0) ?: return@withContext "I could not find a place called \"$city\"."
        val lat = place.optDouble("latitude"); val lon = place.optDouble("longitude")
        val f = fetch("https://api.open-meteo.com/v1/forecast?latitude=$lat&longitude=$lon&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code" +
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&timezone=auto&forecast_days=3") ?: return@withContext "Could not load the forecast."
        val o = JSONObject(f); val cur = o.getJSONObject("current"); val d = o.getJSONObject("daily")
        val sb = StringBuilder()
        sb.append(place.optString("name")).append(", ").append(place.optString("country")).append("\n")
        sb.append("Now: ").append(cur.optDouble("temperature_2m")).append("\u00B0C (feels ").append(cur.optDouble("apparent_temperature")).append("\u00B0C), ")
            .append(describe(cur.optInt("weather_code"))).append(", humidity ").append(cur.optInt("relative_humidity_2m")).append("%, wind ").append(cur.optDouble("wind_speed_10m")).append(" km/h\n")
        val days = d.getJSONArray("time")
        for (i in 0 until days.length()) {
            sb.append(days.getString(i)).append(": ").append(d.getJSONArray("temperature_2m_min").optDouble(i)).append(" to ")
                .append(d.getJSONArray("temperature_2m_max").optDouble(i)).append("\u00B0C, rain chance ").append(d.getJSONArray("precipitation_probability_max").optInt(i)).append("%\n")
        }
        sb.toString().trim()
    }
}
