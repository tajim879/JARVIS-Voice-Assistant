package com.jarvis.assistant.pro

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.URI
import java.security.MessageDigest
import java.util.zip.ZipInputStream

/**
 * Imports ".jsr" (JARVIS System Runtime Package) files on Android.
 *
 * Part 12 scope on Android: packages whose runtime is "declarative-http" (the hardened form of the Part 11 JSON
 * plugin) are validated and installed into the existing [PluginManager], so the AI can call their tools exactly as
 * it calls Part 11 plugins. Packages that need another runtime (js-sandbox, html-ui, workflow, wasm) are refused with
 * a clear explanation: those runtimes are implemented in the desktop app only in this release.
 *
 * The package is never extracted to disk: it is streamed and inspected in memory with hard limits, so a hostile
 * archive (path traversal, zip bomb, executables, tampered contents) cannot touch the file system.
 * The format is specified in jsr/specification/JSR_SPECIFICATION.md.
 */
object JsrImporter {

    private const val MAX_ENTRIES = 2000
    private const val MAX_FILE_BYTES = 5L * 1024 * 1024
    private const val MAX_TOTAL_BYTES = 25L * 1024 * 1024
    private const val MAX_KEPT_JSON_BYTES = 1_048_576
    private const val MAX_MANIFEST_BYTES = 256 * 1024
    private const val CURRENT_VERSION = "12.0.0"

    private val ID_RE = Regex("^[a-z0-9]+(\\.[a-z0-9][a-z0-9-]*)+\$")
    private val SEMVER_RE = Regex("^(\\d+)\\.(\\d+)\\.(\\d+)(?:-[0-9A-Za-z.-]+)?\$")
    private val HOST_RE = Regex("^(\\*\\.)?([a-z0-9-]+\\.)+[a-z]{2,}\$")
    private val PLACEHOLDER = Regex("\\{\\{\\s*\\w+\\s*\\}\\}")

    private val KNOWN_PERMISSIONS = setOf(
        "ai.ask", "ui.show", "notification.send", "voice.speak", "memory.read", "memory.write",
        "memory.user.read", "memory.user.write", "device.info", "workflow.run", "files.select",
        "events.subscribe", "network.http"
    )

    private val FORBIDDEN_EXTENSIONS = setOf(
        ".exe", ".dll", ".so", ".dylib", ".jar", ".apk", ".aab", ".msi", ".bat", ".cmd", ".sh", ".ps1", ".vbs",
        ".scr", ".com", ".lnk", ".app", ".dmg", ".pkg", ".deb", ".rpm", ".class", ".pyc", ".pyd", ".dex", ".bash",
        ".zsh", ".command", ".jse", ".wsf", ".hta", ".cpl", ".msc", ".reg"
    )

    class Permission(val id: String, val reason: String)

    class Inspection(
        val problems: List<String>,
        val warnings: List<String>,
        val id: String,
        val name: String,
        val version: String,
        val author: String,
        val runtime: String,
        val hosts: List<String>,
        val permissions: List<Permission>,
        val toolNames: List<String>,
        val toolJsons: List<String>,
        val integrity: String
    ) {
        val ok: Boolean get() = problems.isEmpty()
    }

    private fun failed(problems: List<String>, warnings: List<String>): Inspection =
        Inspection(problems, warnings, "", "", "", "", "", emptyList(), emptyList(), emptyList(), emptyList(), "none")

    private fun unsafeName(name: String): String? {
        if (name.isEmpty() || name.contains('\u0000') || name.contains('\\') || name.startsWith("/")) return "unsafe path"
        if (name.length >= 2 && name[1] == ':') return "unsafe path"
        val parts = name.trimEnd('/').split('/')
        if (parts.any { it.isEmpty() || it == "." || it == ".." }) return "path traversal or empty segment"
        if (name.length > 200 || parts.size > 12) return "path too long or too deep"
        return null
    }

    private fun extensionOf(name: String): String {
        val dot = name.lastIndexOf('.')
        val slash = name.lastIndexOf('/')
        return if (dot > slash && dot >= 0) name.substring(dot).lowercase() else ""
    }

    private fun looksExecutable(head: ByteArray): Boolean {
        fun starts(vararg b: Int): Boolean {
            if (head.size < b.size) return false
            for (i in b.indices) if ((head[i].toInt() and 0xFF) != b[i]) return false
            return true
        }
        return starts(0x4D, 0x5A) ||                       // MZ (Windows)
            starts(0x7F, 0x45, 0x4C, 0x46) ||              // ELF
            starts(0xCA, 0xFE, 0xBA, 0xBE) ||              // Java class / macOS universal
            starts(0xFE, 0xED, 0xFA, 0xCE) || starts(0xFE, 0xED, 0xFA, 0xCF) ||
            starts(0xCE, 0xFA, 0xED, 0xFE) || starts(0xCF, 0xFA, 0xED, 0xFE) ||
            starts(0x64, 0x65, 0x78, 0x0A)                 // Android DEX
    }

    private fun hex(bytes: ByteArray): String {
        val sb = StringBuilder()
        for (b in bytes) sb.append(String.format("%02x", b.toInt() and 0xFF))
        return sb.toString()
    }

    private fun version(text: String): Triple<Int, Int, Int>? {
        val m = SEMVER_RE.find(text) ?: return null
        return Triple(m.groupValues[1].toInt(), m.groupValues[2].toInt(), m.groupValues[3].toInt())
    }

    private fun isNewer(a: Triple<Int, Int, Int>, b: Triple<Int, Int, Int>): Boolean {
        if (a.first != b.first) return a.first > b.first
        if (a.second != b.second) return a.second > b.second
        return a.third > b.third
    }

    private fun strings(arr: JSONArray?): List<String> {
        val out = ArrayList<String>()
        if (arr == null) return out
        for (i in 0 until arr.length()) out.add(arr.optString(i, ""))
        return out
    }

    private fun hostAllowed(host: String, allowed: List<String>): Boolean {
        val h = host.lowercase()
        for (a in allowed) {
            if (h == a) return true
            if (a.startsWith("*.") && h.endsWith(a.substring(1))) return true
        }
        return false
    }

    /** Reads and validates a .jsr stream completely in memory. Never throws for hostile input. */
    fun inspect(input: InputStream): Inspection {
        val problems = ArrayList<String>()
        val warnings = ArrayList<String>()
        val kept = HashMap<String, ByteArray>()
        val hashes = HashMap<String, String>()
        val seen = HashSet<String>()
        var total = 0L
        var count = 0

        try {
            ZipInputStream(input).use { zip ->
                val buf = ByteArray(8192)
                while (true) {
                    val entry = zip.nextEntry ?: break
                    count++
                    if (count > MAX_ENTRIES) {
                        problems.add("too many entries in the package")
                        break
                    }
                    val name = entry.name
                    val bad = unsafeName(name)
                    if (bad != null) {
                        problems.add("$name: $bad")
                        continue
                    }
                    if (entry.isDirectory) continue
                    if (!seen.add(name.lowercase())) {
                        problems.add("$name: duplicate entry")
                        continue
                    }
                    val ext = extensionOf(name)
                    if (ext in FORBIDDEN_EXTENSIONS) {
                        problems.add("$name: executable or installer files ($ext) are never allowed")
                        continue
                    }
                    val md = MessageDigest.getInstance("SHA-256")
                    val keepJson = ext == ".json"
                    val out = if (keepJson) ByteArrayOutputStream() else null
                    var size = 0L
                    var head = ByteArray(0)
                    var tooBig = false
                    while (true) {
                        val n = zip.read(buf)
                        if (n < 0) break
                        if (size == 0L) head = buf.copyOf(minOf(n, 4))
                        size += n
                        total += n
                        if (size > MAX_FILE_BYTES || total > MAX_TOTAL_BYTES) {
                            tooBig = true
                            break
                        }
                        md.update(buf, 0, n)
                        if (out != null && out.size() < MAX_KEPT_JSON_BYTES) out.write(buf, 0, n)
                    }
                    if (tooBig) {
                        problems.add("$name: file or package is too large")
                        break
                    }
                    if (looksExecutable(head)) {
                        problems.add("$name: the content is an executable program, which is not allowed even if renamed")
                        continue
                    }
                    hashes[name] = hex(md.digest())
                    if (out != null) kept[name] = out.toByteArray()
                }
            }
        } catch (e: Exception) {
            problems.add("the file is not a valid or complete .jsr package")
        }

        val manifestBytes = kept["manifest.json"]
        if (manifestBytes == null) {
            problems.add("manifest.json is missing")
            return failed(problems, warnings)
        }
        if (manifestBytes.size > MAX_MANIFEST_BYTES) {
            problems.add("manifest.json is too large")
            return failed(problems, warnings)
        }
        val m: JSONObject = try {
            JSONObject(String(manifestBytes, Charsets.UTF_8))
        } catch (e: Exception) {
            problems.add("manifest.json is not valid JSON")
            return failed(problems, warnings)
        }

        val id = m.optString("id", "")
        val name = m.optString("name", "")
        val ver = m.optString("version", "")
        val author = m.optString("author", "")
        if (m.optInt("formatVersion", 1) != 1) problems.add("unsupported package format version")
        if (!ID_RE.matches(id)) problems.add("id must look like com.example.weather")
        if (name.isBlank() || name.length > 60) problems.add("name is required (up to 60 characters)")
        if (version(ver) == null) problems.add("version must look like 1.0.0")
        if (author.isBlank()) problems.add("author is required")
        if (!strings(m.optJSONArray("platforms")).contains("android")) problems.add("this extension does not support Android")
        val minVer = version(m.optString("minJarvisVersion", CURRENT_VERSION))
        val cur = version(CURRENT_VERSION)
        if (minVer == null) problems.add("minJarvisVersion is invalid")
        else if (cur != null && isNewer(minVer, cur)) problems.add("this extension needs JARVIS " + m.optString("minJarvisVersion") + " or newer")

        val entry = m.optJSONObject("entry")
        val runtime = entry?.optString("runtime", "") ?: ""
        val entryFile = entry?.optString("file", "") ?: ""
        if (runtime != "declarative-http") {
            problems.add(
                if (runtime.isEmpty()) "entry.runtime is missing"
                else "the \"$runtime\" runtime is not available on Android in this release (it runs in the JARVIS desktop app). Android can install \"declarative-http\" extensions."
            )
        }

        val permissions = ArrayList<Permission>()
        val permArr = m.optJSONArray("permissions")
        if (permArr != null) {
            for (i in 0 until permArr.length()) {
                val p = permArr.optJSONObject(i)
                val pid = p?.optString("id", "") ?: ""
                val reason = p?.optString("reason", "") ?: ""
                if (pid !in KNOWN_PERMISSIONS) problems.add("unknown permission \"$pid\"")
                else if (reason.trim().length < 5) problems.add("permission $pid needs a reason that is shown to the user")
                else permissions.add(Permission(pid, reason.trim()))
            }
        }

        val hosts = ArrayList<String>()
        val netHosts = m.optJSONObject("network")?.optJSONArray("hosts")
        for (h in strings(netHosts)) {
            if (HOST_RE.matches(h)) hosts.add(h) else problems.add("network host \"$h\" must be a domain name (no IP addresses or local names)")
        }
        val wantsNetwork = permissions.any { it.id == "network.http" }
        if (!wantsNetwork) problems.add("a declarative-http extension must request the network.http permission")
        if (hosts.isEmpty()) problems.add("network.hosts must list the hosts the extension calls")

        val toolNames = ArrayList<String>()
        val toolJsons = ArrayList<String>()
        if (runtime == "declarative-http") {
            val data = kept[entryFile]
            if (data == null) {
                problems.add("entry file $entryFile is missing from the package")
            } else {
                try {
                    val root = JSONObject(String(data, Charsets.UTF_8))
                    val arr = root.optJSONArray("tools")
                    val items = ArrayList<JSONObject>()
                    if (arr != null) {
                        for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { items.add(it) }
                    } else {
                        items.add(root)
                    }
                    if (items.isEmpty()) problems.add("$entryFile defines no tools")
                    if (items.size > 20) problems.add("$entryFile defines too many tools")
                    for (item in items) {
                        val text = item.toString()
                        val (plugin, error) = PluginManager.parse(text)
                        if (plugin == null) {
                            problems.add("tool in $entryFile: " + (error ?: "invalid"))
                            continue
                        }
                        val host = try {
                            URI(PLACEHOLDER.replace(plugin.url, "x")).host?.lowercase()
                        } catch (e: Exception) {
                            null
                        }
                        if (host == null) problems.add("tool ${plugin.name}: the URL has no valid host")
                        else if (host.all { it.isDigit() || it == '.' } || host.contains(':') || host == "localhost") problems.add("tool ${plugin.name}: IP addresses and local hosts are not allowed")
                        else if (!hostAllowed(host, hosts)) problems.add("tool ${plugin.name} calls $host, which is not declared in network.hosts")
                        if (toolNames.contains(plugin.name)) problems.add("duplicate tool name ${plugin.name}")
                        toolNames.add(plugin.name)
                        toolJsons.add(text)
                    }
                } catch (e: Exception) {
                    problems.add("$entryFile is not valid JSON")
                }
            }
        }

        var integrity = "none"
        val integBytes = kept["integrity.json"]
        if (integBytes != null) {
            integrity = try {
                val integ = JSONObject(String(integBytes, Charsets.UTF_8))
                val files = integ.getJSONObject("files")
                var ok = integ.optString("algorithm") == "sha256"
                val actual = hashes.filterKeys { it != "integrity.json" && it != "signature.json" }
                if (files.length() != actual.size) ok = false
                for ((fileName, digest) in actual) {
                    if (files.optString(fileName, "") != digest) ok = false
                }
                if (ok) "verified" else "failed"
            } catch (e: Exception) {
                "failed"
            }
            if (integrity == "failed") problems.add("the package contents do not match integrity.json (the file was modified or damaged)")
        } else {
            warnings.add("This package has no integrity manifest, so tampering cannot be detected.")
        }
        if (kept.containsKey("signature.json")) {
            warnings.add("The package is signed, but signatures are not verified on Android in this release; treat it as unsigned.")
        } else {
            warnings.add("The package is unsigned: its author cannot be verified.")
        }

        return Inspection(problems, warnings, id, name, ver, author, runtime, hosts, permissions, toolNames, toolJsons, integrity)
    }

    /** Text for the permission-review dialog (what the user is asked to approve). */
    fun describe(i: Inspection): String {
        val sb = StringBuilder()
        sb.append(i.name).append(' ').append(i.version).append("\nBy ").append(i.author).append('\n')
        sb.append("Integrity: ").append(i.integrity).append("\n\n")
        sb.append("Adds ").append(i.toolNames.size).append(" tool(s) for the assistant: ").append(i.toolNames.joinToString(", ")).append("\n\n")
        sb.append("It will be allowed to send HTTPS requests to:\n")
        for (h in i.hosts) sb.append("  \u2022 ").append(h).append('\n')
        for (p in i.permissions) sb.append("\n").append(p.id).append(" - why: ").append(p.reason)
        if (i.warnings.isNotEmpty()) {
            sb.append("\n\n")
            for (w in i.warnings) sb.append("\u26A0 ").append(w).append('\n')
        }
        sb.append("\nTools that change something (POST/PUT/PATCH) or are marked \"confirm\" still ask you each time.")
        return sb.toString()
    }

    /** Installs the tools into [PluginManager]. Returns an error text, or null on success. */
    fun install(context: Context, i: Inspection): String? {
        if (!i.ok) return i.problems.joinToString("; ")
        for (json in i.toolJsons) {
            val error = PluginManager.install(context, json)
            if (error != null) return error
        }
        return null
    }
}
