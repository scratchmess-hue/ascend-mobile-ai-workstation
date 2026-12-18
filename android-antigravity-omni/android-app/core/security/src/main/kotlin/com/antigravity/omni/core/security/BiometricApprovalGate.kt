package com.antigravity.omni.core.security

import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import com.antigravity.omni.core.model.ApprovalDecision
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.GateRequirement
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap
import kotlin.coroutines.resume

interface BiometricAuthenticator {
    suspend fun authenticate(
        title: String,
        subtitle: String,
        negativeButtonText: String = "Cancel"
    ): Boolean
}

/**
 * Production Android BiometricPrompt wrapper enforcing BIOMETRIC_STRONG (with optional device credential fallback).
 */
class AndroidBiometricAuthenticator(
    private val activityProvider: () -> FragmentActivity?
) : BiometricAuthenticator {

    override suspend fun authenticate(
        title: String,
        subtitle: String,
        negativeButtonText: String
    ): Boolean {
        val activity = activityProvider() ?: return false
        val authenticators = BiometricManager.Authenticators.BIOMETRIC_STRONG or
            BiometricManager.Authenticators.DEVICE_CREDENTIAL

        val canAuth = BiometricManager.from(activity).canAuthenticate(authenticators)
        if (canAuth != BiometricManager.BIOMETRIC_SUCCESS) {
            return false
        }

        return suspendCancellableCoroutine { cont ->
            val executor = ContextCompat.getMainExecutor(activity)
            val callback = object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (cont.isActive) cont.resume(true)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    if (cont.isActive) cont.resume(false)
                }

                override fun onAuthenticationFailed() {
                    // Wait for user retry or cancellation error
                }
            }
            val prompt = BiometricPrompt(activity, executor, callback)
            val promptInfo = BiometricPrompt.PromptInfo.Builder()
                .setTitle(title)
                .setSubtitle(subtitle)
                .setAllowedAuthenticators(authenticators)
                .build()

            activity.runOnUiThread {
                runCatching { prompt.authenticate(promptInfo) }
                    .onFailure { if (cont.isActive) cont.resume(false) }
            }

            cont.invokeOnCancellation {
                activity.runOnUiThread {
                    runCatching { prompt.cancelAuthentication() }
                }
            }
        }
    }
}

/**
 * Coordinates pending Hold-to-Confirm, Notification, A2UI, and BiometricPrompt approvals
 * across the entire app, Floating HUD, and Lock-Screen notification receivers.
 */
class ApprovalGateCoordinator(
    private val biometricAuthenticator: BiometricAuthenticator? = null,
    private val clockMs: () -> Long = { System.currentTimeMillis() }
) {
    private val pendingDeferred = ConcurrentHashMap<String, CompletableDeferred<ApprovalDecision>>()
    private val _pendingRequests = MutableStateFlow<List<ApprovalRequest>>(emptyList())
    val pendingRequests: StateFlow<List<ApprovalRequest>> = _pendingRequests.asStateFlow()

    suspend fun awaitApproval(
        request: ApprovalRequest,
        timeoutMs: Long = 180_000L
    ): ApprovalDecision {
        if (request.riskAssessment.gate == GateRequirement.HARD_BLOCKED) {
            return ApprovalDecision(
                requestId = request.id,
                resolution = ApprovalResolution.DENIED,
                feedback = request.riskAssessment.reasons.joinToString("; "),
                resolvedAtMs = clockMs()
            )
        }
        if (request.riskAssessment.gate == GateRequirement.AUTO_ALLOW) {
            return ApprovalDecision(
                requestId = request.id,
                resolution = ApprovalResolution.APPROVED,
                resolvedAtMs = clockMs()
            )
        }

        val deferred = CompletableDeferred<ApprovalDecision>()
        pendingDeferred[request.id] = deferred
        _pendingRequests.update { current -> current.filterNot { it.id == request.id } + request }

        val decision = try {
            withTimeoutOrNull(timeoutMs) { deferred.await() } ?: ApprovalDecision(
                requestId = request.id,
                resolution = ApprovalResolution.TIMED_OUT,
                feedback = "Approval timed out after ${timeoutMs / 1000}s.",
                resolvedAtMs = clockMs()
            )
        } finally {
            pendingDeferred.remove(request.id)
            _pendingRequests.update { current -> current.filterNot { it.id == request.id } }
        }

        // Enforce hardware BiometricPrompt for TIER_3_CRITICAL actions even after UI tap
        if (request.riskAssessment.gate == GateRequirement.BIOMETRIC_PROMPT_REQUIRED &&
            decision.resolution == ApprovalResolution.APPROVED
        ) {
            val auth = biometricAuthenticator
            val passed = auth?.authenticate(
                title = "Authorize Critical Action",
                subtitle = request.intent.ifBlank { request.actionName }
            ) ?: false

            return if (passed) {
                decision.copy(
                    resolution = ApprovalResolution.APPROVED_WITH_BIOMETRIC,
                    resolvedAtMs = clockMs()
                )
            } else {
                ApprovalDecision(
                    requestId = request.id,
                    resolution = ApprovalResolution.DENIED,
                    feedback = "Biometric verification failed or unavailable.",
                    resolvedAtMs = clockMs()
                )
            }
        }

        return decision
    }

    fun resolve(
        requestId: String,
        resolution: ApprovalResolution,
        feedback: String? = null
    ): Boolean {
        val deferred = pendingDeferred.remove(requestId) ?: return false
        _pendingRequests.update { current -> current.filterNot { it.id == requestId } }
        return deferred.complete(
            ApprovalDecision(
                requestId = requestId,
                resolution = resolution,
                feedback = feedback,
                resolvedAtMs = clockMs()
            )
        )
    }

    fun haltAllPending(reason: String = "Emergency kill-switch activated") {
        val keys = pendingDeferred.keys.toList()
        for (id in keys) {
            resolve(id, ApprovalResolution.HALTED, reason)
        }
    }
}
