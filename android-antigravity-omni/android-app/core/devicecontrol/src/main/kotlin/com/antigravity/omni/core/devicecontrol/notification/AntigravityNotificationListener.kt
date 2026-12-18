package com.antigravity.omni.core.devicecontrol.notification

import android.app.Notification
import android.app.RemoteInput
import android.content.Intent
import android.os.Bundle
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.antigravity.omni.core.model.DeviceNotification
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicReference

data class NotificationFilterPolicy(
    val allowedPackages: Set<String> = emptySet(),
    val blockedPackages: Set<String> = emptySet()
) {
    fun isPackagePermitted(packageName: String): Boolean {
        if (blockedPackages.contains(packageName)) return false
        if (allowedPackages.isNotEmpty()) return allowedPackages.contains(packageName)
        return true
    }
}

/**
 * Process-local bridge to AntigravityNotificationListener supporting live notification streams,
 * structured reading, dismissal, and headless RemoteInput inline replies (WhatsApp/Telegram/SMS/Slack).
 */
object NotificationBridge {
    private val serviceRef = AtomicReference<AntigravityNotificationListener?>(null)
    private val replyActions = ConcurrentHashMap<String, Pair<Notification.Action, RemoteInput>>()

    @Volatile
    private var filterPolicy: NotificationFilterPolicy = NotificationFilterPolicy()

    private val _notifications = MutableStateFlow<List<DeviceNotification>>(emptyList())
    val notifications: StateFlow<List<DeviceNotification>> = _notifications.asStateFlow()

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    fun updateFilterPolicy(policy: NotificationFilterPolicy) {
        filterPolicy = policy
        serviceRef.get()?.refreshSnapshot()
    }

    fun currentPolicy(): NotificationFilterPolicy = filterPolicy

    internal fun attach(service: AntigravityNotificationListener) {
        serviceRef.set(service)
        _connected.value = true
    }

    internal fun detach(service: AntigravityNotificationListener) {
        if (serviceRef.compareAndSet(service, null)) {
            _connected.value = false
            replyActions.clear()
        }
    }

    internal fun publishSnapshot(
        items: List<DeviceNotification>,
        actions: Map<String, Pair<Notification.Action, RemoteInput>>
    ) {
        replyActions.clear()
        replyActions.putAll(actions)
        _notifications.value = items
    }

    fun listNotifications(packageFilter: String? = null): List<DeviceNotification> {
        val current = _notifications.value
        return if (packageFilter.isNullOrBlank()) current
        else current.filter { it.packageName.equals(packageFilter, ignoreCase = true) }
    }

    fun dismiss(key: String): Boolean {
        val service = serviceRef.get() ?: return false
        return runCatching {
            service.cancelNotification(key)
            true
        }.getOrDefault(false)
    }

    /**
     * Executes an inline RemoteInput reply directly on the notification's PendingIntent
     * without launching the target messaging app's foreground UI.
     */
    fun replyInline(key: String, replyText: String): Boolean {
        val service = serviceRef.get() ?: return false
        val (action, remoteInput) = replyActions[key] ?: return false
        val intent = Intent()
        val bundle = Bundle().apply {
            putCharSequence(remoteInput.resultKey, replyText)
        }
        RemoteInput.addResultsToIntent(arrayOf(remoteInput), intent, bundle)
        return runCatching {
            action.actionIntent.send(service, 0, intent)
            true
        }.getOrDefault(false)
    }
}

class AntigravityNotificationListener : NotificationListenerService() {

    override fun onListenerConnected() {
        super.onListenerConnected()
        NotificationBridge.attach(this)
        refreshSnapshot()
    }

    override fun onListenerDisconnected() {
        NotificationBridge.detach(this)
        super.onListenerDisconnected()
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        refreshSnapshot()
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        refreshSnapshot()
    }

    fun refreshSnapshot() {
        val policy = NotificationBridge.currentPolicy()
        val active = runCatching { activeNotifications?.toList().orEmpty() }.getOrDefault(emptyList())
        val items = mutableListOf<DeviceNotification>()
        val actionsMap = mutableMapOf<String, Pair<Notification.Action, RemoteInput>>()

        for (sbn in active) {
            if (!policy.isPackagePermitted(sbn.packageName)) continue
            val notif = sbn.notification ?: continue
            val extras = notif.extras
            val title = extras?.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
            val text = extras?.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString()
                ?: extras?.getCharSequence(Notification.EXTRA_TEXT)?.toString().orEmpty()

            val replyPair = findInlineReplyAction(notif)
            if (replyPair != null) {
                actionsMap[sbn.key] = replyPair
            }

            val label = runCatching {
                val appInfo = packageManager.getApplicationInfo(sbn.packageName, 0)
                packageManager.getApplicationLabel(appInfo).toString()
            }.getOrDefault(sbn.packageName)

            items += DeviceNotification(
                key = sbn.key,
                packageName = sbn.packageName,
                appLabel = label,
                title = title,
                text = text,
                postedAtMs = sbn.postTime,
                canInlineReply = replyPair != null,
                replyActionLabel = replyPair?.first?.title?.toString(),
                category = notif.category
            )
        }
        NotificationBridge.publishSnapshot(items.sortedByDescending { it.postedAtMs }, actionsMap)
    }

    private fun findInlineReplyAction(notification: Notification): Pair<Notification.Action, RemoteInput>? {
        val actions = notification.actions ?: return null
        for (action in actions) {
            val inputs = action.remoteInputs ?: continue
            val input = inputs.firstOrNull { it.allowFreeFormInput }
            if (input != null && action.actionIntent != null) {
                return action to input
            }
        }
        return null
    }
}
