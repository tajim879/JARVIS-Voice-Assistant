package com.jarvis.assistant.ui.part12

import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Matrix
import android.os.Bundle
import android.view.Gravity
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.ai.ChatEngine
import com.jarvis.assistant.ai.ChatMedia
import com.jarvis.assistant.ui.chat.ChatMediaViews
import kotlinx.coroutines.launch

/** Full screen picture: pinch to zoom, drag to move. Save to the gallery, share, or ask the AI to edit it (the result appears in the chat). */
class ImageViewerActivity : AppCompatActivity() {
    companion object { const val EXTRA_PATH = "path" }

    private lateinit var path: String
    private val matrix = Matrix()
    private var bmp: Bitmap? = null
    private lateinit var iv: ImageView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        path = intent.getStringExtra(EXTRA_PATH) ?: run { finish(); return }
        bmp = ChatMediaViews.decode(path, 2048)
        val root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        iv = ImageView(this).apply { scaleType = ImageView.ScaleType.MATRIX; setImageBitmap(bmp) }
        root.addView(iv, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        iv.post { fit() }

        val scale = ScaleGestureDetector(this, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScale(d: ScaleGestureDetector): Boolean { matrix.postScale(d.scaleFactor, d.scaleFactor, d.focusX, d.focusY); iv.imageMatrix = matrix; return true }
        })
        var lx = 0f; var ly = 0f
        iv.setOnTouchListener { _, e ->
            scale.onTouchEvent(e)
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> { lx = e.x; ly = e.y }
                MotionEvent.ACTION_MOVE -> if (!scale.isInProgress && e.pointerCount == 1) { matrix.postTranslate(e.x - lx, e.y - ly); iv.imageMatrix = matrix; lx = e.x; ly = e.y }
            }
            true
        }

        val bar = LinearLayout(this).apply { gravity = Gravity.CENTER; setBackgroundColor(Color.parseColor("#CC000000")); setPadding(0, UiKit.dp(this@ImageViewerActivity, 8), 0, UiKit.dp(this@ImageViewerActivity, 12)) }
        fun action(text: String, run: () -> Unit) {
            bar.addView(TextView(this).apply {
                this.text = text; setTextColor(Color.WHITE); textSize = 14f; gravity = Gravity.CENTER
                setPadding(UiKit.dp(this@ImageViewerActivity, 14), UiKit.dp(this@ImageViewerActivity, 12), UiKit.dp(this@ImageViewerActivity, 14), UiKit.dp(this@ImageViewerActivity, 12))
                setOnClickListener { run() }
            })
        }
        action("Save") { Toast.makeText(this, ChatMedia.saveToGallery(this, path), Toast.LENGTH_LONG).show() }
        action("Share") { try { ChatMedia.share(this, path) } catch (e: Exception) { Toast.makeText(this, "Could not share", Toast.LENGTH_SHORT).show() } }
        action("Edit with AI") { askEdit() }
        action("Close") { finish() }
        root.addView(bar, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM))
        setContentView(root)
    }

    private fun fit() {
        val b = bmp ?: return
        val vw = iv.width.toFloat(); val vh = iv.height.toFloat()
        val s = minOf(vw / b.width, vh / b.height)
        matrix.reset(); matrix.postScale(s, s); matrix.postTranslate((vw - b.width * s) / 2f, (vh - b.height * s) / 2f)
        iv.imageMatrix = matrix
    }

    private fun askEdit() {
        val input = UiKit.input(this, "e.g. make the sky purple, remove the background").apply { setSingleLine(false); minLines = 2 }
        AlertDialog.Builder(this).setTitle("Edit this picture").setView(input)
            .setPositiveButton("Edit") { _, _ ->
                val t = input.text.toString().trim()
                if (t.isEmpty()) return@setPositiveButton
                JarvisApp.instance.appScope.launch { ChatEngine.editImage(applicationContext, path, t) }
                Toast.makeText(this, "Editing ... the result appears in the Chat", Toast.LENGTH_LONG).show()
                finish()
            }.setNegativeButton("Cancel", null).show()
    }
}
