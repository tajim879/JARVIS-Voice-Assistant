package com.jarvis.assistant.data.repository

import com.jarvis.assistant.data.model.ChatTurn
import com.jarvis.assistant.data.preferences.AppPreferences
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

class ChatRepository(private val preferences: AppPreferences) {

    private val _turns = MutableStateFlow<List<ChatTurn>>(emptyList())
    val turns: StateFlow<List<ChatTurn>> = _turns.asStateFlow()

    init {
        // A reply that was still pending when the app was closed can never arrive: mark it.
        _turns.value = preferences.loadChatHistory().map {
            if (it.jarvisResponse == com.jarvis.assistant.ai.ChatEngine.THINKING) it.copy(jarvisResponse = "\u26A0 No answer (the app was closed). Send it again.") else it
        }
    }

    /** Typed chat: shows the user message at once with a "thinking" reply; [complete] fills it in later. */
    @Synchronized
    fun addPending(userText: String, attachments: List<String> = emptyList()): String {
        val turn = ChatTurn(userTranscript = userText.trim(), jarvisResponse = com.jarvis.assistant.ai.ChatEngine.THINKING, attachments = attachments.ifEmpty { null })
        val list = _turns.value.toMutableList()
        list.add(turn)
        if (list.size > 100) list.removeAt(0)
        _turns.value = list
        return turn.id
    }

    @Synchronized
    fun complete(id: String, text: String, outputs: List<String> = emptyList()) {
        val list = _turns.value.map { if (it.id == id) it.copy(jarvisResponse = text.trim(), outputs = outputs.ifEmpty { it.outputs }) else it }
        _turns.value = list
        preferences.saveChatHistory(list)
    }

    @Synchronized
    fun addTurn(userText: String, jarvisText: String) {
        val cleanUser = userText.trim()
        val cleanJarvis = jarvisText.trim()

        if (cleanUser.isEmpty() && cleanJarvis.isEmpty()) return

        val currentList = _turns.value.toMutableList()

        if (currentList.isNotEmpty()) {
            val last = currentList.last()
            if (last.userTranscript == cleanUser && last.jarvisResponse == cleanJarvis) {
                return
            }
        }

        val newTurn = ChatTurn(
            userTranscript = cleanUser.ifEmpty { "(Audio query)" },
            jarvisResponse = cleanJarvis.ifEmpty { "(Audio response)" }
        )

        currentList.add(newTurn)
        if (currentList.size > 100) {
            currentList.removeAt(0)
        }

        _turns.value = currentList
        preferences.saveChatHistory(currentList)
    }

    @Synchronized
    fun clearHistory() {
        _turns.value = emptyList()
        preferences.clearChatHistory()
    }
}
