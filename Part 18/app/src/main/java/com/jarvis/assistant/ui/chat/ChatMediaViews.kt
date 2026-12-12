package com.jarvis.assistant.ui.chat

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.util.LruCache
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import com.jarvis.assistant.ai.ChatMedia
import com.jarvis.assistant.ui.part12.ImageViewerActivity
import com.jarvis.assistant.ui.part12.UiKit
import java.io.File
import java.util.concurrent.Executors

/** Thumbnails and file chips shown inside chat bubbles. Pictures load in the background and are cached, so scrolling stays smooth on weak phones. */
object ChatMediaViews {
    private val cache = object : LruCache<String, Bitmap>(24) {}
    private val pool = Executors.newFixedThreadPool(2)
    private val main = Handler(Looper.getMainLooper())
    const val TAG = "media_row"

    fun decode(path: String, maxPx: Int): Bitmap? = try {
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, o)
        var s = 1
        while (o.outWidth / (s * 2) >= maxPx && o.outHeight / (s * 2) >= maxPx) s *= 2
        BitmapFactory.decodeFile(path, BitmapFactory.Options().apply { inSampleSize = s })
    } catch (e: Throwable) { null }

    private fun load(path: String, iv: ImageView, maxPx: Int) {
        iv.tag = path
        val key = path + "@" + maxPx
        cache.get(key)?.let { iv.setImageBitmap(it); return }
        iv.setImageDrawable(null)
        pool.execute {
            val bmp = decode(path, maxPx) ?: return@execute
            cache.put(key, bmp)
            main.post { if (iv.tag == path) iv.setImageBitmap(bmp) }
        }
    }

    /** A row with pictures (tap = full screen viewer) and file chips (tap = open / share / save). */
    fun row(ctx: Context, paths: List<String>, imageDp: Int): LinearLayout? {
        val existing = paths.filter { File(it).exists() }
        if (existing.isEmpty()) return null
        val col = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; tag = TAG; gravity = Gravity.START }
        val imgs = LinearLayout(ctx)
        val px = UiKit.dp(ctx, imageDp)
        for (p in existing.filter { ChatMedia.isImage(it) }.take(4)) {
            val iv = ImageView(ctx).apply {
                scaleType = ImageView.ScaleType.CENTER_CROP
                background = GradientDrawable().apply { setColor(Color.parseColor("#22000000")); cornerRadius = UiKit.dp(ctx, 12).toFloat() }
                clipToOutline = true
                setOnClickListener { ctx.startActivity(Intent(ctx, ImageViewerActivity::class.java).putExtra(ImageViewerActivity.EXTRA_PATH, p)) }
            }
            imgs.addView(iv, LinearLayout.LayoutParams(px, px).apply { rightMargin = UiKit.dp(ctx, 6); topMargin = UiKit.dp(ctx, 6) })
            load(p, iv, px * 2)
        }
        if (imgs.childCount > 0) col.addView(imgs)
        for (p in existing.filter { !ChatMedia.isImage(it) }) {
            val f = File(p)
            val chip = TextView(ctx).apply {
                text = "\uD83D\uDCC4 " + f.name + "  (" + (f.length() / 1024).coerceAtLeast(1) + " KB)"
                textSize = 13f; setTextColor(UiKit.primary(ctx))
                setPadding(UiKit.dp(ctx, 12), UiKit.dp(ctx, 8), UiKit.dp(ctx, 12), UiKit.dp(ctx, 8))
                background = GradientDrawable().apply { setColor(Color.parseColor("#22808080")); cornerRadius = UiKit.dp(ctx, 14).toFloat() }
                setOnClickListener { fileMenu(ctx, p) }
            }
            col.addView(chip, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = UiKit.dp(ctx, 6) })
        }
        return col
    }

    fun fileMenu(ctx: Context, path: String) {
        AlertDialog.Builder(ctx).setTitle(File(path).name).setItems(arrayOf("Open", "Share", "Save to Downloads")) { _, i ->
            try {
                when (i) {
                    0 -> ChatMedia.open(ctx, path)
                    1 -> ChatMedia.share(ctx, path)
                    else -> Toast.makeText(ctx, ChatMedia.saveToDownloads(ctx, path), Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) { Toast.makeText(ctx, "Could not do that: " + e.message, Toast.LENGTH_LONG).show() }
        }.show()
    }
}
