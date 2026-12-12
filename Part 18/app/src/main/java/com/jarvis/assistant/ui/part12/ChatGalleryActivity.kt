package com.jarvis.assistant.ui.part12

import android.content.Intent
import android.os.Bundle
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.ai.ChatMedia
import com.jarvis.assistant.ui.chat.ChatMediaViews
import com.jarvis.assistant.util.ThemeManager
import java.io.File

/** Everything picture or file related from the chat in one place (also opens with the /gallery command). */
class ChatGalleryActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        ThemeManager.applyTheme(this)
        super.onCreate(savedInstanceState)
        val col = UiKit.page(this, "Chat pictures and files")
        val imgs = ChatMedia.allImages(this)
        col.addView(UiKit.label(this, "Pictures", 16f, bold = true))
        if (imgs.isEmpty()) col.addView(UiKit.label(this, "No pictures yet. Attach one in Chat or type /image a red sports car.", 12f, muted = true))
        val size = (resources.displayMetrics.widthPixels - UiKit.dp(this, 32 + 16)) / 3
        var row: LinearLayout? = null
        imgs.forEachIndexed { i, p ->
            if (i % 3 == 0) { row = LinearLayout(this); col.addView(row) }
            val iv = ImageView(this).apply {
                scaleType = ImageView.ScaleType.CENTER_CROP; tag = p
                setOnClickListener { startActivity(Intent(this@ChatGalleryActivity, ImageViewerActivity::class.java).putExtra(ImageViewerActivity.EXTRA_PATH, p)) }
            }
            row!!.addView(iv, LinearLayout.LayoutParams(size, size).apply { rightMargin = UiKit.dp(this@ChatGalleryActivity, 4); bottomMargin = UiKit.dp(this@ChatGalleryActivity, 4) })
            Thread { val b = ChatMediaViews.decode(p, size * 2); iv.post { if (iv.tag == p) iv.setImageBitmap(b) } }.start()
        }
        val files = ChatMedia.allFiles(this).filter { !ChatMedia.isImage(it) }
        col.addView(UiKit.label(this, "Files", 16f, bold = true).also { it.setPadding(0, UiKit.dp(this, 16), 0, 0) })
        if (files.isEmpty()) col.addView(UiKit.label(this, "No files yet. Ask Jarvis: make me a CSV of ... or zip these files.", 12f, muted = true))
        for (p in files) col.addView(UiKit.chip(this, "\uD83D\uDCC4 " + File(p).name, false) { ChatMediaViews.fileMenu(this, p) })
    }
}
