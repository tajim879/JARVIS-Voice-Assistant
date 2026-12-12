package com.jarvis.assistant.ui.chat

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import androidx.activity.result.contract.ActivityResultContracts
import com.jarvis.assistant.ai.ChatAttachment
import com.jarvis.assistant.ai.ChatEngine
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.background.JarvisConversationService
import com.jarvis.assistant.databinding.FragmentChatBinding
import com.jarvis.assistant.ui.home.MainActivity
import com.jarvis.assistant.ui.home.MainViewModel
import kotlinx.coroutines.launch

class ChatFragment : Fragment() {

    private var _binding: FragmentChatBinding? = null
    private val binding get() = _binding!!
    private val viewModel: MainViewModel get() = (requireActivity() as MainActivity).viewModel

    private val chatAdapter = JarvisChatAdapter(
        onEditUserMessage = { text ->
            binding.etMessageInput.setText(text)
            binding.etMessageInput.setSelection(text.length)
            binding.etMessageInput.requestFocus()
        }
    )

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentChatBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        com.jarvis.assistant.util.ThemeManager.applyDynamicBackground(binding.root)

        // Setup Chat List
        binding.rvChatMessages.layoutManager = LinearLayoutManager(requireContext()).apply {
            stackFromEnd = true
        }
        binding.rvChatMessages.adapter = chatAdapter

        // Send Message
        binding.btnSendMessage.setOnClickListener {
            sendMessage()
        }

        // New Chat / Clear
        binding.btnChatNew.setOnClickListener {
            AlertDialog.Builder(requireContext())
                .setTitle("New Conversation")
                .setMessage("Start a new conversation and clear current history?")
                .setPositiveButton("New Chat") { _, _ ->
                    JarvisApp.instance.chatRepository.clearHistory()
                }
                .setNegativeButton("Cancel", null)
                .show()
        }

        // Back / Menu
        binding.btnChatMenu.setOnClickListener {
            (activity as? MainActivity)?.selectTab(MainActivity.TAB_HOME)
        }

        binding.btnAttach.setOnClickListener { showAttachMenu() }
        binding.tvAttachment.setOnClickListener {
            attachment = null; mode = "normal"
            refreshAttachment()
        }

        observeChatTurns()
    }

    private var attachment: ChatAttachment? = null
    private var mode = "normal"          // normal | deep | research

    private val pickImage = registerForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        if (uri != null) loadImage(uri)
    }
    private val takePhoto = registerForActivityResult(ActivityResultContracts.TakePicturePreview()) { bmp: Bitmap? ->
        if (bmp != null) {
            attachment = ChatAttachment("photo.jpg", toJpeg(bmp), "image/jpeg", null)
            refreshAttachment()
        }
    }
    private val cameraPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) takePhoto.launch(null) else Toast.makeText(requireContext(), "Camera permission is needed", Toast.LENGTH_SHORT).show()
    }
    private val pickPdf = registerForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        if (uri != null) try {
            val bytes = requireContext().contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: return@registerForActivityResult
            if (bytes.size > 18_000_000) { Toast.makeText(requireContext(), "PDF is bigger than 18 MB", Toast.LENGTH_LONG).show(); return@registerForActivityResult }
            attachment = ChatAttachment("document.pdf", null, "application/pdf", null, bytes)
            refreshAttachment()
        } catch (e: Exception) { Toast.makeText(requireContext(), "Could not read that PDF", Toast.LENGTH_SHORT).show() }
    }
    private val pickFile = registerForActivityResult(ActivityResultContracts.GetContent()) { uri: Uri? ->
        if (uri != null) loadFile(uri)
    }

    private fun showAttachMenu() {
        val items = arrayOf("Photo from gallery", "Take a photo", "File (text / code)", "PDF document (Gemini or Claude)",
            if (mode == "deep") "Deep thinking: ON (tap to turn off)" else "Deep thinking (plan, answer, check)",
            if (mode == "research") "Deep research: ON (tap to turn off)" else "Deep research (web + sources)",
            "My pictures and files", "Draw a picture")
        AlertDialog.Builder(requireContext())
            .setTitle("Add to message")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> pickImage.launch("image/*")
                    1 -> if (androidx.core.content.ContextCompat.checkSelfPermission(requireContext(), android.Manifest.permission.CAMERA)
                        == android.content.pm.PackageManager.PERMISSION_GRANTED) takePhoto.launch(null)
                    else cameraPermission.launch(android.Manifest.permission.CAMERA)
                    2 -> pickFile.launch("*/*")
                    3 -> pickPdf.launch("application/pdf")
                    4 -> { mode = if (mode == "deep") "normal" else "deep"; refreshAttachment() }
                    5 -> { mode = if (mode == "research") "normal" else "research"; refreshAttachment() }
                    6 -> startActivity(android.content.Intent(requireContext(), com.jarvis.assistant.ui.part12.ChatGalleryActivity::class.java))
                    else -> { binding.etMessageInput.setText("/image "); binding.etMessageInput.setSelection(binding.etMessageInput.text?.length ?: 0) }
                }
            }
            .show()
    }

    private fun toJpeg(bmp: Bitmap): ByteArray {
        val longest = maxOf(bmp.width, bmp.height).toFloat()
        val scaled = if (longest > 1600f) {
            val k = 1600f / longest
            Bitmap.createScaledBitmap(bmp, (bmp.width * k).toInt(), (bmp.height * k).toInt(), true)
        } else bmp
        val out = java.io.ByteArrayOutputStream()
        scaled.compress(Bitmap.CompressFormat.JPEG, 85, out)
        return out.toByteArray()
    }

    private fun loadImage(uri: Uri) {
        try {
            val bmp = requireContext().contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it) } ?: return
            attachment = ChatAttachment("picture.jpg", toJpeg(bmp), "image/jpeg", null)
            refreshAttachment()
        } catch (e: Exception) {
            Toast.makeText(requireContext(), "Could not open that picture", Toast.LENGTH_SHORT).show()
        }
    }

    private fun loadFile(uri: Uri) {
        try {
            val ctx = requireContext()
            val mime = ctx.contentResolver.getType(uri) ?: ""
            if (mime.startsWith("image/")) { loadImage(uri); return }
            val name = ctx.contentResolver.query(uri, null, null, null, null)?.use { c ->
                val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                if (c.moveToFirst() && i >= 0) c.getString(i) else null
            } ?: "file.txt"
            val text = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes().take(200_000).toByteArray().toString(Charsets.UTF_8) } ?: return
            if (text.count { it == '\u0000' } > 5) {
                Toast.makeText(ctx, "That file is not text. Use a text, code, csv or json file.", Toast.LENGTH_LONG).show()
                return
            }
            attachment = ChatAttachment(name, null, "text/plain", text)
            refreshAttachment()
        } catch (e: Exception) {
            Toast.makeText(requireContext(), "Could not read that file", Toast.LENGTH_SHORT).show()
        }
    }

    private fun refreshAttachment() {
        val a = attachment
        val tag = when (mode) { "deep" -> "\uD83E\uDDE0 Deep thinking"; "research" -> "\uD83D\uDD0E Deep research"; else -> "" }
        val parts = listOfNotNull(if (a != null) "\uD83D\uDCCE " + a.name else null, tag.ifEmpty { null })
        binding.tvAttachment.visibility = if (parts.isEmpty()) View.GONE else View.VISIBLE
        if (parts.isNotEmpty()) binding.tvAttachment.text = parts.joinToString("   ") + "   \u2715"
    }

    private fun sendMessage() {
        val text = binding.etMessageInput.text?.toString()?.trim() ?: ""
        val file = attachment
        if (text.isBlank() && file == null) return
        binding.etMessageInput.text?.clear()
        attachment = null
        refreshAttachment()

        val ctx = requireContext().applicationContext
        val liveGemini = !text.startsWith("/") && mode == "normal" && JarvisConversationService.isServiceRunning() &&
            com.jarvis.assistant.ai.AiSettings.active(ctx) == com.jarvis.assistant.ai.AiProvider.GEMINI && file == null
        if (liveGemini) {
            JarvisConversationService.sendTextMessage(text)   // voice session is open: the answer is also spoken
            return
        }
        val m = mode; mode = "normal"; refreshAttachment()
        JarvisApp.instance.appScope.launch { ChatEngine.send(ctx, text, file, m) }
    }

    private fun observeChatTurns() {
        viewLifecycleOwner.lifecycleScope.launch {
            viewLifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                viewModel.chatTurns.collect { turns ->
                    chatAdapter.submitList(turns) {
                        if (turns.isNotEmpty()) {
                            binding.rvChatMessages.smoothScrollToPosition(turns.size - 1)
                        }
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        if (_binding != null) {
            com.jarvis.assistant.util.ThemeManager.applyDynamicBackground(binding.root)
        }
    }

    override fun onHiddenChanged(hidden: Boolean) {
        super.onHiddenChanged(hidden)
        if (!hidden && _binding != null) {
            binding.root.visibility = View.VISIBLE
            com.jarvis.assistant.util.ThemeManager.applyDynamicBackground(binding.root)
        } else if (hidden && _binding != null) {
            binding.root.visibility = View.GONE
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }
}
