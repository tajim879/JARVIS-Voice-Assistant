package com.jarvis.assistant.pro

import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/**
 * Part 13: accepts (almost) any kind of plugin and turns it into a .jva package.
 *
 *  .jva                      as is
 *  .json  JARVIS tool        {"name","url","method",...}                    -> 1 tool
 *  .json  OpenAPI 3          {"openapi","servers","paths"} (JSON, not YAML) -> up to 12 tools (GET / POST)
 *  .json  ChatGPT plugin     ai-plugin.json {"name_for_model","description_for_model"} -> instructions (+ OpenAPI if it is inside)
 *  .json  tool list          OpenAI / Claude / Gemini / MCP function schemas -> instructions only (they have no web address to call)
 *  .html / .htm              a game or app (runs offline in the app)
 *  .py / .js / .bat / .ps1   a PC script (runs on the PC after Allow)
 *  .md / .txt                instructions that are added to Jarvis's brain
 */
object PluginImporter {

    class Result(val jva: String?, val message: String)

    private fun id(name: String): String {
        val s = name.lowercase(Locale.ROOT).replace(Regex("[^a-z0-9]+"), "_").trim('_').take(36)
        return if (s.length >= 2) s else "plugin_" + (System.currentTimeMillis() % 10000)
    }

    private fun wrap(name: String, category: String, description: String): JSONObject =
        JSONObject().put("jva", 1).put("id", id(name)).put("name", name.take(60)).put("category", category).put("description", description.take(300))

    fun convert(fileName: String, text: String): Result {
        val lower = fileName.lowercase(Locale.ROOT)
        val base = fileName.substringBeforeLast('.', fileName).ifBlank { "plugin" }
        try {
            when {
                lower.endsWith(".jva") -> return Result(text, "jva")
                lower.endsWith(".html") || lower.endsWith(".htm") -> {
                    val o = wrap(base, "games", "Imported app / game (opens offline).").put("html", text)
                    return Result(o.toString(), "html app")
                }
                lower.endsWith(".py") || lower.endsWith(".js") || lower.endsWith(".bat") || lower.endsWith(".ps1") || lower.endsWith(".sh") -> {
                    val o = wrap(base, "tools", "Imported PC script (" + lower.substringAfterLast('.') + ").").put("python", text)
                    return Result(o.toString(), "PC script")
                }
                lower.endsWith(".md") || lower.endsWith(".txt") -> {
                    val o = wrap(base, "coding", "Imported instructions.").put("instructions", text.take(4000))
                    return Result(o.toString(), "instructions")
                }
                lower.endsWith(".yaml") || lower.endsWith(".yml") ->
                    return Result(null, "YAML plugins are not supported yet. Convert the OpenAPI file to JSON first (any online YAML to JSON converter).")
            }
            val trimmed = text.trim()
            if (trimmed.startsWith("[")) return fromToolList(base, JSONArray(trimmed))
            val o = JSONObject(trimmed)
            return when {
                o.optInt("jva", 0) >= 1 -> Result(trimmed, "jva")
                o.has("openapi") || o.has("swagger") -> fromOpenApi(base, o)
                o.has("name_for_model") || o.has("description_for_model") -> fromAiPlugin(base, o)
                o.has("url") && o.has("name") -> {
                    val jva = wrap(o.optString("name"), "tools", o.optString("description")).put("tools", JSONArray().put(o))
                    Result(jva.toString(), "tool")
                }
                o.has("tools") || o.has("functions") -> fromToolList(base, o.optJSONArray("tools") ?: o.optJSONArray("functions") ?: JSONArray())
                o.has("mcpServers") -> Result(null, "MCP server configs start local programs, which a phone cannot run. Export the server's tools as OpenAPI JSON, or run the server on the PC and use a .jva with a python part.")
                o.has("name") && (o.has("parameters") || o.has("input_schema") || o.has("inputSchema")) -> fromToolList(base, JSONArray().put(o))
                else -> Result(null, "I could not recognise this plugin format. Supported: .jva, JARVIS tool JSON, OpenAPI JSON, ChatGPT ai-plugin.json, tool lists, .html, .py, .md/.txt.")
            }
        } catch (e: Exception) {
            return Result(null, "Could not read the file: " + (e.message ?: e.javaClass.simpleName).take(120))
        }
    }

    private fun fromAiPlugin(base: String, o: JSONObject): Result {
        val name = o.optString("name_for_human", o.optString("name_for_model", base))
        val jva = wrap(name, "tools", o.optString("description_for_human", ""))
            .put("instructions", "Plugin \"" + name + "\": " + o.optString("description_for_model", o.optString("description_for_human")).take(1500))
        return Result(jva.toString(), "ChatGPT plugin manifest (instructions only; add its OpenAPI JSON as a second plugin to call its API)")
    }

    private fun fromToolList(base: String, arr: JSONArray): Result {
        val sb = StringBuilder("Available tool descriptions (cannot be called from the phone, use them as knowledge):\n")
        var n = 0
        for (i in 0 until arr.length()) {
            val t = arr.optJSONObject(i) ?: continue
            val f = t.optJSONObject("function") ?: t
            val name = f.optString("name")
            if (name.isBlank()) continue
            sb.append("- ").append(name).append(": ").append(f.optString("description").take(200)).append('\n')
            n++
        }
        if (n == 0) return Result(null, "No tools found in that list.")
        val jva = wrap(base, "tools", "$n imported tool descriptions").put("instructions", sb.toString().take(4000))
        return Result(jva.toString(), "tool list (instructions only: these schemas have no web address to call)")
    }

    private fun fromOpenApi(base: String, o: JSONObject): Result {
        val server = o.optJSONArray("servers")?.optJSONObject(0)?.optString("url", "")?.trimEnd('/').orEmpty()
        if (!server.startsWith("https://")) return Result(null, "The OpenAPI file needs servers[0].url starting with https://")
        val info = o.optJSONObject("info")
        val title = info?.optString("title", base) ?: base
        val paths = o.optJSONObject("paths") ?: return Result(null, "No paths in the OpenAPI file.")
        val tools = JSONArray()
        val keys = paths.keys()
        while (keys.hasNext() && tools.length() < 12) {
            val path = keys.next()
            val item = paths.optJSONObject(path) ?: continue
            for (method in listOf("get", "post")) {
                val op = item.optJSONObject(method) ?: continue
                if (tools.length() >= 12) break
                val name = id(op.optString("operationId", method + "_" + path)).take(32)
                val desc = op.optString("summary", op.optString("description", "$method $path")).take(200).ifBlank { "$method $path" }
                val params = JSONObject()
                val required = JSONArray()
                var url = server + path
                val query = ArrayList<String>()
                val plist = op.optJSONArray("parameters") ?: JSONArray()
                for (j in 0 until plist.length()) {
                    val p = plist.optJSONObject(j) ?: continue
                    val pn = p.optString("name")
                    if (!Regex("^\\w{1,32}$").matches(pn) || params.length() >= 8) continue
                    val type = p.optJSONObject("schema")?.optString("type", "string") ?: "string"
                    params.put(pn, JSONObject().put("type", if (type in setOf("string", "number", "integer", "boolean")) type else "string").put("description", p.optString("description")))
                    if (p.optBoolean("required")) required.put(pn)
                    when (p.optString("in")) {
                        "path" -> url = url.replace("{$pn}", "{{$pn}}")
                        "query" -> query.add("$pn={{$pn}}")
                    }
                }
                val tool = JSONObject().put("name", name).put("description", desc).put("method", method.uppercase(Locale.ROOT)).put("params", params).put("required", required)
                if (method == "post") {
                    val props = op.optJSONObject("requestBody")?.optJSONObject("content")?.optJSONObject("application/json")
                        ?.optJSONObject("schema")?.optJSONObject("properties")
                    val body = StringBuilder("{")
                    if (props != null) {
                        val pk = props.keys()
                        while (pk.hasNext() && params.length() < 8) {
                            val k = pk.next()
                            if (!Regex("^\\w{1,32}$").matches(k)) continue
                            val type = props.optJSONObject(k)?.optString("type", "string") ?: "string"
                            val ok = type in setOf("string", "number", "integer", "boolean")
                            params.put(k, JSONObject().put("type", if (ok) type else "string").put("description", props.optJSONObject(k)?.optString("description").orEmpty()))
                            if (body.length > 1) body.append(',')
                            body.append("\"$k\":").append(if (!ok || type == "string") "\"{{$k}}\"" else "{{$k}}")
                        }
                    }
                    body.append('}')
                    tool.put("body", body.toString())
                    tool.put("headers", JSONObject().put("Content-Type", "application/json"))
                    tool.put("confirm", true)
                }
                if (query.isNotEmpty()) url += "?" + query.joinToString("&")
                tool.put("url", url)
                tools.put(tool)
            }
        }
        if (tools.length() == 0) return Result(null, "No GET/POST operations could be converted.")
        val jva = wrap(title, "tools", "OpenAPI: " + tools.length() + " tool(s)").put("tools", tools)
            .put("instructions", "Plugin \"$title\" provides web tools; use them when the user's request matches.")
        return Result(jva.toString(), "OpenAPI -> " + tools.length() + " tool(s). If the API needs a key, edit the .jva and add it under headers.")
    }
}
