package com.antigravity.omni.feature.platform.notifications

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import java.util.concurrent.atomic.AtomicReference

object NotificationActionBridge {
    private val approvalRef = AtomicReference<ApprovalGateCoordinator?>(null)
    private val killSwitchRef = AtomicReference<HardwareKillSwitch?>(null)
    private val inlinePromptRef = AtomicReference<((String) -> Unit)?>(null)

    fun bind(
        approvalGate: ApprovalGateCoordinator,
        killSwitch: HardwareKillSwitch,
        onInlinePrompt: (String) -> Unit
    ) {
        approvalRef.set(approvalGate)
        killSwitchRef.set(killSwitch)
        inlinePromptRef.set(onInlinePrompt)
    }

    internal fun approve(requestId: String) {
        approvalRef.get()?.resolve(requestId, ApprovalResolution.APPROVED, "Approved from notification shade")
    }

    internal fun reject(requestId: String) {
        approvalRef.get()?.resolve(requestId, ApprovalResolution.DENIED, "Rejected from notification shade")
    }

    internal fun haltAll() {
        killSwitchRef.get()?.triggerHalt(KillSwitchTrigger.NOTIFICATION_HALT_ACTION, "Halted from notification shade")
    }

    internal fun deliverInlineReply(requestId: String?, text: String) {
        if (!requestId.isNullOrBlank()) {
            approvalRef.get()?.resolve(requestId, ApprovalResolution.APPROVED, text)
        } else {
            inlinePromptRef.get()?.invoke(text)
        }
    }
}

/**
 * Lock-screen & notification-shade expandable approval notifications with Approve, Reject,
 * Emergency HALT, and RemoteInput inline voice/text reply actions.
 */
class OmniNotificationCenter(private val context: Context) {

    fun ensureChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_MISSIONS, "Active Missions", NotificationManager.IMPORTANCE_LOW)
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_APPROVALS, "Agent Safety & Artifact Approvals", NotificationManager.IMPORTANCE_HIGH)
        )
    }

    fun postApprovalNotification(request: ApprovalRequest) {
        ensureChannels()
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

        val approveIntent = Intent(ACTION_APPROVE_ARTIFACT).apply {
            setPackage(context.packageName)
            putExtra(EXTRA_REQUEST_ID, request.id)
        }
        val rejectIntent = Intent(ACTION_REJECT_ARTIFACT).apply {
            setPackage(context.packageName)
            putExtra(EXTRA_REQUEST_ID, request.id)
        }
        val haltIntent = Intent(ACTION_HALT_ALL).apply { setPackage(context.packageName) }
        val replyIntent = Intent(ACTION_INLINE_REPLY).apply {
            setPackage(context.packageName)
            putExtra(EXTRA_REQUEST_ID, request.id)
        }

        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val mutableFlags = PendingIntent.FLAG_UPDATE_CURRENT or
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0

        val remoteInput = RemoteInput.Builder(KEY_INLINE_REPLY)
            .setLabel("Approve with instruction or voice note...")
            .build()

        val replyAction = Notification.Action.Builder(
            android.R.drawable.ic_menu_send,
            "Reply",
            PendingIntent.getBroadcast(context, request.id.hashCode() + 3, replyIntent, mutableFlags)
        ).addRemoteInput(remoteInput).build()

        val approveAction = Notification.Action.Builder(
            android.R.drawable.checkbox_on_background,
            "Approve",
            PendingIntent.getBroadcast(context, request.id.hashCode() + 1, approveIntent, flags)
        ).build()

        val haltAction = Notification.Action.Builder(
            android.R.drawable.ic_delete,
            "HALT",
            PendingIntent.getBroadcast(context, request.id.hashCode() + 2, haltIntent, flags)
        ).build()

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_APPROVALS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context)
        }

        val notification = builder
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Approval Required • ${request.actionName}")
            .setContentText(request.intent)
            .setStyle(
                Notification.BigTextStyle().bigText(
                    "${request.intent}\nTier: ${request.riskAssessment.tier.name}\n${request.geminiSafetyExplanation.orEmpty()}"
                )
            )
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .addAction(approveAction)
            .addAction(replyAction)
            .addAction(haltAction)
            .setAutoCancel(true)
            .build()

        nm.notify(request.id.hashCode(), notification)
    }

    companion object {
        const val CHANNEL_MISSIONS = "omni_active_missions"
        const val CHANNEL_APPROVALS = "omni_safety_approvals"
        const val ACTION_APPROVE_ARTIFACT = "com.antigravity.omni.ACTION_APPROVE_ARTIFACT"
        const val ACTION_REJECT_ARTIFACT = "com.antigravity.omni.ACTION_REJECT_ARTIFACT"
        const val ACTION_HALT_ALL = "com.antigravity.omni.ACTION_HALT_ALL"
        const val ACTION_INLINE_REPLY = "com.antigravity.omni.ACTION_INLINE_REPLY"
        const val EXTRA_REQUEST_ID = "extra_request_id"
        const val KEY_INLINE_REPLY = "key_inline_reply"
    }
}

class MissionNotificationActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val reqId = intent.getStringExtra(OmniNotificationCenter.EXTRA_REQUEST_ID)
        when (intent.action) {
            OmniNotificationCenter.ACTION_APPROVE_ARTIFACT -> if (reqId != null) NotificationActionBridge.approve(reqId)
            OmniNotificationCenter.ACTION_REJECT_ARTIFACT -> if (reqId != null) NotificationActionBridge.reject(reqId)
            OmniNotificationCenter.ACTION_HALT_ALL -> NotificationActionBridge.haltAll()
            OmniNotificationCenter.ACTION_INLINE_REPLY -> {
                val results = RemoteInput.getResultsFromIntent(intent)
                val reply = results?.getCharSequence(OmniNotificationCenter.KEY_INLINE_REPLY)?.toString().orEmpty()
                if (reply.isNotBlank()) {
                    NotificationActionBridge.deliverInlineReply(reqId, reply)
                }
            }
        }
    }
}
