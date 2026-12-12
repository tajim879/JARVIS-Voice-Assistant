package com.jarvis.assistant.data.model

import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

data class ChatTurn(
    val id: String = UUID.randomUUID().toString(),
    val userTranscript: String,
    val jarvisResponse: String,
    val timestamp: Long = System.currentTimeMillis(),
    /** Part 18: pictures / files the user attached (paths inside the app). Null in old saved chats. */
    val attachments: List<String>? = null,
    /** Part 18: pictures / files Jarvis made for this answer. */
    val outputs: List<String>? = null
) {
    val formattedTime: String
        get() {
            val sdf = SimpleDateFormat("HH:mm:ss", Locale.getDefault())
            return sdf.format(Date(timestamp))
        }
}
