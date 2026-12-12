package com.jarvis.assistant.ai

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import java.io.File
import java.util.Locale

/** Pictures and files that belong to the chat: stored inside the app, shown in the history, can be viewed, saved to the phone and shared. */
object ChatMedia {
    fun dir(c: Context, name: String): File = File(c.applicationContext.filesDir, name).apply { if (!exists()) mkdirs() }

    fun saveImage(c: Context, bytes: ByteArray): String {
        val png = bytes.size > 8 && bytes[0] == 0x89.toByte() && bytes[1] == 0x50.toByte()
        val f = File(dir(c, "chat_media"), "img_" + System.currentTimeMillis() + "_" + (bytes.size % 997) + if (png) ".png" else ".jpg")
        f.writeBytes(bytes)
        return f.absolutePath
    }

    fun saveFile(c: Context, name: String, bytes: ByteArray): String {
        val safe = name.replace(Regex("[^A-Za-z0-9._ -]"), "_").take(80).ifBlank { "file" }
        val d = File(dir(c, "chat_files"), System.currentTimeMillis().toString())
        d.mkdirs()
        val f = File(d, safe)
        f.writeBytes(bytes)
        return f.absolutePath
    }

    fun isImage(path: String): Boolean = path.lowercase(Locale.ROOT).let { it.endsWith(".jpg") || it.endsWith(".jpeg") || it.endsWith(".png") || it.endsWith(".webp") }

    fun mimeOf(path: String): String = when (path.substringAfterLast('.', "").lowercase(Locale.ROOT)) {
        "png" -> "image/png"; "jpg", "jpeg" -> "image/jpeg"; "webp" -> "image/webp"; "pdf" -> "application/pdf"
        "zip" -> "application/zip"; "txt", "md", "py", "kt", "js", "css", "java", "c", "cpp", "sh", "bat", "ps1", "log" -> "text/plain"
        "html", "htm" -> "text/html"; "json" -> "application/json"; "csv" -> "text/csv"; "xml" -> "text/xml"
        "docx" -> "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else -> "application/octet-stream"
    }

    fun uri(c: Context, path: String): Uri = FileProvider.getUriForFile(c, c.packageName + ".fileprovider", File(path))

    fun open(c: Context, path: String) {
        val i = Intent(Intent.ACTION_VIEW).setDataAndType(uri(c, path), mimeOf(path)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        try { c.startActivity(i) } catch (e: Exception) { share(c, path) }
    }

    fun share(c: Context, path: String) {
        val i = Intent(Intent.ACTION_SEND).setType(mimeOf(path)).putExtra(Intent.EXTRA_STREAM, uri(c, path)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        c.startActivity(Intent.createChooser(i, "Share").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** Saves a picture to the phone gallery (Pictures/JARVIS). Returns a message for the user. */
    fun saveToGallery(c: Context, path: String): String {
        val f = File(path)
        return try {
            if (Build.VERSION.SDK_INT >= 29) {
                val v = ContentValues().apply {
                    put(MediaStore.Images.Media.DISPLAY_NAME, f.name); put(MediaStore.Images.Media.MIME_TYPE, mimeOf(path))
                    put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/JARVIS")
                }
                val u = c.contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, v) ?: return "Could not save"
                c.contentResolver.openOutputStream(u)?.use { it.write(f.readBytes()) }
                "Saved to Gallery (Pictures/JARVIS)"
            } else {
                val out = File(c.getExternalFilesDir(Environment.DIRECTORY_PICTURES), f.name); out.writeBytes(f.readBytes()); "Saved to " + out.absolutePath
            }
        } catch (e: Exception) { "Could not save: " + e.message }
    }

    /** Saves any file to the phone's Downloads folder. */
    fun saveToDownloads(c: Context, path: String): String {
        val f = File(path)
        return try {
            if (Build.VERSION.SDK_INT >= 29) {
                val v = ContentValues().apply { put(MediaStore.Downloads.DISPLAY_NAME, f.name); put(MediaStore.Downloads.MIME_TYPE, mimeOf(path)); put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/JARVIS") }
                val u = c.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v) ?: return "Could not save"
                c.contentResolver.openOutputStream(u)?.use { it.write(f.readBytes()) }
                "Saved to Downloads/JARVIS"
            } else {
                val out = File(c.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), f.name); out.writeBytes(f.readBytes()); "Saved to " + out.absolutePath
            }
        } catch (e: Exception) { "Could not save: " + e.message }
    }

    fun allImages(c: Context): List<String> = (dir(c, "chat_media").listFiles() ?: emptyArray()).filter { isImage(it.name) }.sortedByDescending { it.lastModified() }.map { it.absolutePath }
    fun allFiles(c: Context): List<String> = (dir(c, "chat_files").listFiles() ?: emptyArray()).flatMap { d -> d.listFiles()?.toList() ?: emptyList() }.sortedByDescending { it.lastModified() }.map { it.absolutePath }
}
