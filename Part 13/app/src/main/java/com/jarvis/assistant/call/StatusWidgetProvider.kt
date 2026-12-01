package com.jarvis.assistant.call

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews
import com.jarvis.assistant.R

/**
 * Resizable home-screen widget: the "Now I am ..." options (sleep, eat, play ...). Tap one to select it,
 * tap it again to unselect it. With one selected, Jarvis answers unknown callers; with none, calls ring you.
 */
class StatusWidgetProvider : AppWidgetProvider() {

    companion object {
        private const val ACTION_TOGGLE = "com.jarvis.assistant.STATUS_TOGGLE"
        private const val EXTRA_NAME = "status_name"
        private val IDS = intArrayOf(R.id.w_opt0, R.id.w_opt1, R.id.w_opt2, R.id.w_opt3, R.id.w_opt4, R.id.w_opt5, R.id.w_opt6, R.id.w_opt7)

        fun refreshAll(context: Context) {
            val mgr = AppWidgetManager.getInstance(context)
            val ids = mgr.getAppWidgetIds(ComponentName(context, StatusWidgetProvider::class.java))
            for (id in ids) mgr.updateAppWidget(id, build(context))
        }

        private fun build(context: Context): RemoteViews {
            val v = RemoteViews(context.packageName, R.layout.widget_status)
            val selected = CallAssistantStore.selected(context)
            v.setTextViewText(R.id.w_title, if (selected == null) "Now I am: free (calls ring you)" else "Now I am: $selected")
            val list = CallAssistantStore.statuses(context)
            for ((i, viewId) in IDS.withIndex()) {
                val name = list.getOrNull(i)
                if (name == null) { v.setViewVisibility(viewId, android.view.View.GONE); continue }
                v.setViewVisibility(viewId, android.view.View.VISIBLE)
                v.setTextViewText(viewId, name)
                v.setInt(viewId, "setBackgroundResource", if (name == selected) R.drawable.bg_widget_chip_on else R.drawable.bg_widget_chip)
                val intent = Intent(context, StatusWidgetProvider::class.java).setAction(ACTION_TOGGLE).putExtra(EXTRA_NAME, name)
                v.setOnClickPendingIntent(viewId, PendingIntent.getBroadcast(context, 100 + i, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            }
            return v
        }
    }

    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray) {
        for (id in appWidgetIds) appWidgetManager.updateAppWidget(id, build(context))
    }

    override fun onAppWidgetOptionsChanged(context: Context, appWidgetManager: AppWidgetManager, appWidgetId: Int, newOptions: android.os.Bundle?) {
        appWidgetManager.updateAppWidget(appWidgetId, build(context))
    }

    override fun onReceive(context: Context, intent: Intent) {
        super.onReceive(context, intent)
        if (intent.action == ACTION_TOGGLE) {
            val name = intent.getStringExtra(EXTRA_NAME) ?: return
            CallAssistantStore.toggle(context, name)   // also refreshes widgets and the PC
        }
    }
}
