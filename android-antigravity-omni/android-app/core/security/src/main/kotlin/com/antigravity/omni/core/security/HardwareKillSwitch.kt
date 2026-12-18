package com.antigravity.omni.core.security

import com.antigravity.omni.core.model.KillSwitchEvent
import com.antigravity.omni.core.model.KillSwitchTrigger
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * Hardware Emergency Kill-Switch (<50ms deterministic abort path).
 *
 * Monitors Volume-Down double-press and Volume-Down hold events from Accessibility key filtering,
 * plus Floating HUD "HALT" pill and Notification halt actions. Synchronously fires registered
 * instant-abort hooks (coroutine cancellation, gesture release, virtual display freeze).
 */
class HardwareKillSwitch(
    private val doublePressWindowMs: Long = 450L,
    private val longHoldThresholdMs: Long = 750L,
    private val clockMs: () -> Long = { System.currentTimeMillis() }
) {
    private val haltedFlag = AtomicBoolean(false)
    private val lastVolumeDownPressMs = AtomicLong(0L)
    private val volumeDownPressedAtMs = AtomicLong(0L)

    private val abortHooks = CopyOnWriteArrayList<(KillSwitchEvent) -> Unit>()

    private val _isHalted = MutableStateFlow(false)
    val isHalted: StateFlow<Boolean> = _isHalted.asStateFlow()

    private val _events = MutableSharedFlow<KillSwitchEvent>(extraBufferCapacity = 16)
    val events: SharedFlow<KillSwitchEvent> = _events.asSharedFlow()

    fun isHaltedNow(): Boolean = haltedFlag.get()

    fun registerAbortHook(hook: (KillSwitchEvent) -> Unit): () -> Unit {
        abortHooks.add(hook)
        return { abortHooks.remove(hook) }
    }

    /**
     * Feed raw Volume-Down key events (ACTION_DOWN / ACTION_UP) from AccessibilityService.onKeyEvent.
     * Returns true if the event triggered an emergency halt.
     */
    fun onVolumeDownEvent(isKeyDown: Boolean, repeatCount: Int = 0): Boolean {
        val now = clockMs()
        if (isKeyDown) {
            if (repeatCount == 0) {
                volumeDownPressedAtMs.set(now)
                val previousPress = lastVolumeDownPressMs.getAndSet(now)
                if (previousPress > 0L && (now - previousPress) in 1L..doublePressWindowMs) {
                    lastVolumeDownPressMs.set(0L)
                    triggerHalt(
                        trigger = KillSwitchTrigger.VOLUME_DOWN_DOUBLE_PRESS,
                        note = "Volume-Down double-pressed within ${now - previousPress}ms"
                    )
                    return true
                }
            } else {
                val pressStart = volumeDownPressedAtMs.get()
                if (pressStart > 0L && (now - pressStart) >= longHoldThresholdMs) {
                    volumeDownPressedAtMs.set(0L)
                    triggerHalt(
                        trigger = KillSwitchTrigger.VOLUME_DOWN_LONG_HOLD,
                        note = "Volume-Down held for ${now - pressStart}ms"
                    )
                    return true
                }
            }
        } else {
            val pressStart = volumeDownPressedAtMs.getAndSet(0L)
            if (pressStart > 0L && (now - pressStart) >= longHoldThresholdMs) {
                triggerHalt(
                    trigger = KillSwitchTrigger.VOLUME_DOWN_LONG_HOLD,
                    note = "Volume-Down released after ${now - pressStart}ms hold"
                )
                return true
            }
        }
        return false
    }

    fun triggerHalt(trigger: KillSwitchTrigger, note: String = ""): KillSwitchEvent {
        val event = KillSwitchEvent(
            trigger = trigger,
            timestampMs = clockMs(),
            latencyTargetMs = 50L,
            note = note
        )
        haltedFlag.set(true)
        _isHalted.value = true
        _events.tryEmit(event)

        // Execute synchronous abort hooks immediately (zero coroutine dispatch delay)
        for (hook in abortHooks) {
            runCatching { hook(event) }
        }
        return event
    }

    fun reset() {
        haltedFlag.set(false)
        _isHalted.value = false
        lastVolumeDownPressMs.set(0L)
        volumeDownPressedAtMs.set(0L)
    }
}
