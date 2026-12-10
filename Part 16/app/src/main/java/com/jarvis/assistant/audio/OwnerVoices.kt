package com.jarvis.assistant.audio

import android.content.Context
import com.jarvis.assistant.JarvisApp
import org.json.JSONArray
import org.json.JSONObject

/**
 * Part 16: up to THREE owners. Slot 1 keeps living in the old owner-voice preferences (so the old enrollment screen still works),
 * slots 2 and 3 are stored here. Jarvis answers a voice only when it matches ANY enrolled owner.
 */
object OwnerVoices {
    const val MAX = 3
    private const val PREFS = "jarvis_owner_voices"

    class Owner(val slot: Int, val name: String, val master: FloatArray, val samples: List<FloatArray>)

    private fun p(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun toJson(v: FloatArray): JSONArray { val a = JSONArray(); v.forEach { a.put(it.toDouble()) }; return a }
    private fun fromJson(a: JSONArray): FloatArray = FloatArray(a.length()) { a.getDouble(it).toFloat() }

    fun name(c: Context, slot: Int): String = p(c).getString("name$slot", "")?.ifBlank { null } ?: "Owner $slot"

    fun enrolled(c: Context, slot: Int): Boolean =
        if (slot == 1) JarvisApp.instance.preferences.hasOwnerVoiceProfile() else p(c).getString("master$slot", "").orEmpty().isNotBlank()

    fun count(c: Context): Int = (1..MAX).count { enrolled(c, it) }

    fun save(c: Context, slot: Int, name: String, master: FloatArray, samples: List<FloatArray>) {
        p(c).edit().putString("name$slot", name.trim()).apply()
        if (slot == 1) {
            JarvisApp.instance.preferences.saveOwnerVoiceProfile(master, samples)   // also switches the owner lock on
        } else {
            val s = JSONArray(); samples.forEach { s.put(toJson(it)) }
            p(c).edit().putString("master$slot", toJson(master).toString()).putString("samples$slot", s.toString()).apply()
            JarvisApp.instance.preferences.isOwnerVoiceEnabled = true
        }
    }

    fun delete(c: Context, slot: Int) {
        if (slot == 1) JarvisApp.instance.preferences.clearOwnerVoiceProfile()
        else p(c).edit().remove("master$slot").remove("samples$slot").remove("name$slot").apply()
        // another owner may still exist: keep the lock on for them
        if (count(c) > 0) JarvisApp.instance.preferences.isOwnerVoiceEnabled = true
    }

    /** Extra owners (slots 2 and 3) that the matcher must also accept. */
    fun extras(c: Context): List<Owner> {
        val out = ArrayList<Owner>()
        for (slot in 2..MAX) {
            val m = p(c).getString("master$slot", "").orEmpty()
            if (m.isBlank()) continue
            try {
                val master = fromJson(JSONArray(m))
                val sa = JSONArray(p(c).getString("samples$slot", "[]"))
                val samples = (0 until sa.length()).map { fromJson(sa.getJSONArray(it)) }
                out.add(Owner(slot, name(c, slot), master, samples))
            } catch (e: Exception) { /* broken profile: ignored */ }
        }
        return out
    }
}
