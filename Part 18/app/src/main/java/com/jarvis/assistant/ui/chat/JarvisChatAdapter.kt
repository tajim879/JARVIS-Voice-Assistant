package com.jarvis.assistant.ui.chat

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Toast
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.jarvis.assistant.data.model.ChatTurn
import com.jarvis.assistant.databinding.ItemNairaChatMessageBinding

class JarvisChatAdapter(
    private val onEditUserMessage: ((String) -> Unit)? = null
) : ListAdapter<ChatTurn, JarvisChatAdapter.MessageViewHolder>(DiffCallback) {

    companion object DiffCallback : DiffUtil.ItemCallback<ChatTurn>() {
        override fun areItemsTheSame(oldItem: ChatTurn, newItem: ChatTurn): Boolean = oldItem.id == newItem.id
        override fun areContentsTheSame(oldItem: ChatTurn, newItem: ChatTurn): Boolean = oldItem == newItem
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): MessageViewHolder {
        val binding = ItemNairaChatMessageBinding.inflate(
            LayoutInflater.from(parent.context),
            parent,
            false
        )
        return MessageViewHolder(binding)
    }

    override fun onBindViewHolder(holder: MessageViewHolder, position: Int) {
        holder.bind(getItem(position))
    }

    inner class MessageViewHolder(
        private val binding: ItemNairaChatMessageBinding
    ) : RecyclerView.ViewHolder(binding.root) {

        fun bind(turn: ChatTurn) {
            val context = binding.root.context

            // User Bubble
            if (turn.userTranscript.isNotBlank()) {
                binding.layoutUserContainer.visibility = View.VISIBLE
                binding.tvUserMessage.text = turn.userTranscript

                // Part 18: pictures / files the user attached stay visible in the history
                for (i in binding.layoutUserContainer.childCount - 1 downTo 0) {
                    if (binding.layoutUserContainer.getChildAt(i).tag == ChatMediaViews.TAG) binding.layoutUserContainer.removeViewAt(i)
                }
                ChatMediaViews.row(context, turn.attachments.orEmpty(), 120)?.let { binding.layoutUserContainer.addView(it, 0) }

                binding.btnUserCopy.setOnClickListener {
                    copyToClipboard(context, "User message", turn.userTranscript)
                }

                binding.btnUserEdit.setOnClickListener {
                    onEditUserMessage?.invoke(turn.userTranscript)
                }
            } else {
                binding.layoutUserContainer.visibility = View.GONE
            }

            // Assistant Bubble
            if (turn.jarvisResponse.isNotBlank()) {
                binding.layoutAssistantContainer.visibility = View.VISIBLE
                val textColor = com.jarvis.assistant.ui.part12.UiKit.primary(context)
                if (turn.jarvisResponse == com.jarvis.assistant.ai.ChatEngine.THINKING) {
                    binding.layoutAssistantBody.removeAllViews()
                    binding.layoutAssistantBody.addView(android.widget.TextView(context).apply {
                        text = "Jarvis is thinking ..."; setTextColor(textColor); alpha = 0.7f
                    })
                } else {
                    MarkdownRenderer.render(context, binding.layoutAssistantBody, turn.jarvisResponse, textColor)
                    // pictures, files and zips that Jarvis made for this answer
                    ChatMediaViews.row(context, turn.outputs.orEmpty(), 220)?.let { binding.layoutAssistantBody.addView(it) }
                }

                binding.btnAssistantCopy.setOnClickListener {
                    copyToClipboard(context, "Jarvis response", turn.jarvisResponse)
                }

                binding.btnAssistantPlay.setOnClickListener {
                    Toast.makeText(context, "Playing response...", Toast.LENGTH_SHORT).show()
                }
            } else {
                binding.layoutAssistantContainer.visibility = View.GONE
            }
        }

        private fun copyToClipboard(context: Context, label: String, text: String) {
            val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            val clip = ClipData.newPlainText(label, text)
            clipboard.setPrimaryClip(clip)
            Toast.makeText(context, "Copied to clipboard", Toast.LENGTH_SHORT).show()
        }
    }
}
