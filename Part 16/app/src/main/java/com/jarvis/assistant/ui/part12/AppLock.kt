package com.jarvis.assistant.ui.part12

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.view.Gravity
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.jarvis.assistant.util.ThemeManager

/** Optional app lock: fingerprint / face / screen lock before JARVIS opens (Android's own prompt, no extra library). */
object AppLock {
    private const val PREFS = "jarvis_security"
    private var unlockedAt = 0L
    private var overlay: FrameLayout? = null

    fun enabled(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("lock", false)
    fun setEnabled(c: Context, v: Boolean) { c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("lock", v).apply(); unlockedAt = 0L }
    fun privacyMode(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("privacy", false)
    fun setPrivacyMode(c: Context, v: Boolean) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("privacy", v).apply()

    /** Call from onStart: shows a cover and the system unlock prompt when the lock is on and the app was away for more than a minute. */
    fun guard(activity: Activity) {
        if (!enabled(activity) || System.currentTimeMillis() - unlockedAt < 60_000L) return
        if (overlay?.parent != null) return
        val root = activity.findViewById<ViewGroup>(android.R.id.content)
        val cover = FrameLayout(activity).apply { isClickable = true; elevation = 500f }
        ThemeManager.applyDynamicBackground(cover)
        val col = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
        col.addView(TextView(activity).apply { text = "JARVIS is locked"; textSize = 22f; setTextColor(UiKit.primary(activity)); gravity = Gravity.CENTER })
        col.addView(UiKit.button(activity, "Unlock") { prompt(activity, cover, root) })
        cover.addView(col, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT).apply { setMargins(UiKit.dp(activity, 48), 0, UiKit.dp(activity, 48), 0) })
        root.addView(cover); overlay = cover
        prompt(activity, cover, root)
    }

    private fun done(cover: FrameLayout, root: ViewGroup) { unlockedAt = System.currentTimeMillis(); root.removeView(cover); overlay = null }

    @Suppress("DEPRECATION")
    private fun prompt(activity: Activity, cover: FrameLayout, root: ViewGroup) {
        if (Build.VERSION.SDK_INT >= 30) {
            val p = BiometricPrompt.Builder(activity).setTitle("Unlock JARVIS")
                .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_WEAK or BiometricManager.Authenticators.DEVICE_CREDENTIAL).build()
            p.authenticate(CancellationSignal(), activity.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult?) { done(cover, root) }
            })
        } else {
            val km = activity.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
            if (!km.isDeviceSecure) { done(cover, root); return }          // no screen lock set on the phone: nothing to ask
            @Suppress("DEPRECATION") val i = km.createConfirmDeviceCredentialIntent("Unlock JARVIS", null)
            if (i != null) { pendingCover = cover to root; activity.startActivityForResult(i, 7712) } else done(cover, root)
        }
    }

    private var pendingCover: Pair<FrameLayout, ViewGroup>? = null
    /** Call from Activity.onActivityResult on Android 9 and below. */
    fun onResult(requestCode: Int, resultCode: Int) {
        if (requestCode != 7712) return
        if (resultCode == Activity.RESULT_OK) pendingCover?.let { done(it.first, it.second) }
    }
}
