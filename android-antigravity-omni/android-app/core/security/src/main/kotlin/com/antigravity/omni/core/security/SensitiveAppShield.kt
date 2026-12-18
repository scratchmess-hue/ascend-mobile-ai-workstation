package com.antigravity.omni.core.security

import com.antigravity.omni.core.model.SecurityPolicyConfig

/**
 * Default blocklist and runtime shield protecting banking, payment, 2FA authenticator,
 * password manager, and FLAG_SECURE windows from autonomous inspection or interaction.
 */
class SensitiveAppShield(
    initialPolicy: SecurityPolicyConfig = SecurityPolicyConfig()
) {
    @Volatile
    private var policy: SecurityPolicyConfig = initialPolicy

    fun updatePolicy(newPolicy: SecurityPolicyConfig) {
        policy = newPolicy
    }

    fun currentPolicy(): SecurityPolicyConfig = policy

    fun isPackageBlocked(packageName: String?): Boolean {
        if (packageName.isNullOrBlank()) return false
        val normalized = packageName.trim().lowercase()
        val current = policy

        if (current.explicitlyAllowedPackages.any { it.equals(normalized, ignoreCase = true) }) {
            return false
        }
        if (current.customBlockedPackages.any { it.equals(normalized, ignoreCase = true) }) {
            return true
        }
        if (DEFAULT_SENSITIVE_PACKAGES.contains(normalized)) {
            return true
        }
        return SENSITIVE_PACKAGE_KEYWORDS.any { keyword -> normalized.contains(keyword) }
    }

    fun isWindowBlocked(packageName: String?, isFlagSecure: Boolean): Boolean {
        if (isFlagSecure && policy.blockFlagSecureWindows) return true
        return isPackageBlocked(packageName)
    }

    fun blockReason(packageName: String?, isFlagSecure: Boolean): String? {
        if (isFlagSecure && policy.blockFlagSecureWindows) {
            return "Window carries FLAG_SECURE; screen capture and automation are shielded."
        }
        if (isPackageBlocked(packageName)) {
            return "Package '$packageName' is protected by the Sensitive App Shield (banking, 2FA, or password manager)."
        }
        return null
    }

    companion object {
        val DEFAULT_SENSITIVE_PACKAGES: Set<String> = setOf(
            // Password managers
            "com.x8bit.bitwarden",
            "com.agilebits.onepassword",
            "com.onepassword.android",
            "com.lastpass.lpandroid",
            "com.dashlane",
            "keepass2android.keepass2android",
            "com.kunzisoft.keepass.free",
            "com.protonpass.android",
            // 2FA authenticators
            "com.google.android.apps.authenticator2",
            "com.authy.authy",
            "com.azure.authenticator",
            "com.beemdevelopment.aegis",
            "com.duo.mobile",
            "com.yubico.yubioath",
            // Payment & financial apps
            "com.google.android.apps.walletnfcrel",
            "com.paypal.android.p2pmobile",
            "com.venmo",
            "com.squareup.cash",
            "com.chase.sig.android",
            "com.infonow.bofa",
            "com.wf.wellsfargomobile",
            "com.citi.citimobile",
            "com.revolut.revolut",
            "co.uk.getmondo",
            "com.coinbase.android",
            "io.metamask",
            "com.binance.dev",
            "com.robinhood.android",
            "com.phonepe.app",
            "net.one97.paytm",
            "com.google.android.apps.nbu.paisa.user",
            // System credential & biometric surfaces
            "com.android.credentialmanager",
            "com.android.systemui.biometrics"
        )

        val SENSITIVE_PACKAGE_KEYWORDS: List<String> = listOf(
            "bank",
            "banking",
            "wallet",
            "authenticator",
            "keepass",
            "bitwarden",
            "1password",
            "lastpass",
            "dashlane",
            "protonpass",
            "vault",
            "crypto",
            "brokerage",
            "payments"
        )
    }
}
