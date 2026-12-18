package com.antigravity.omni.core.security

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

interface SecretVault {
    fun putSecret(alias: String, plaintext: String)
    fun getSecret(alias: String): String?
    fun deleteSecret(alias: String)
    fun listAliases(): Set<String>
    fun clearAll()
}

/**
 * Hardware-backed Android Keystore AES-256-GCM Secret Vault.
 * Attempts StrongBox Keymaster first on supported hardware and falls back cleanly to TEE Keystore.
 * Stores IV + authenticated ciphertext per alias in app-private storage (never plaintext, never logged).
 */
class AndroidKeystoreSecretVault(
    context: Context,
    private val masterKeyAlias: String = "antigravity_omni_vault_master_v1"
) : SecretVault {

    private val vaultDir: File = File(context.noBackupFilesDir, "omni_secret_vault").apply {
        if (!exists()) mkdirs()
    }

    private val lock = Any()

    override fun putSecret(alias: String, plaintext: String) {
        val sanitized = sanitizeAlias(alias)
        synchronized(lock) {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.ENCRYPT_MODE, getOrCreateMasterKey())
            val iv = cipher.iv
            val ciphertext = cipher.doFinal(plaintext.toByteArray(Charsets.UTF_8))
            val combined = ByteArray(1 + iv.size + ciphertext.size)
            combined[0] = iv.size.toByte()
            System.arraycopy(iv, 0, combined, 1, iv.size)
            System.arraycopy(ciphertext, 0, combined, 1 + iv.size, ciphertext.size)
            val encoded = Base64.getEncoder().encodeToString(combined)
            val target = File(vaultDir, "$sanitized.enc")
            val temp = File(vaultDir, "$sanitized.enc.tmp")
            temp.writeText(encoded, Charsets.UTF_8)
            if (!temp.renameTo(target)) {
                target.writeText(encoded, Charsets.UTF_8)
                temp.delete()
            }
        }
    }

    override fun getSecret(alias: String): String? {
        val sanitized = sanitizeAlias(alias)
        synchronized(lock) {
            val file = File(vaultDir, "$sanitized.enc")
            if (!file.exists()) return null
            val combined = runCatching { Base64.getDecoder().decode(file.readText(Charsets.UTF_8).trim()) }
                .getOrNull() ?: return null
            if (combined.size < 14) return null
            val ivLen = combined[0].toInt() and 0xFF
            if (ivLen <= 0 || 1 + ivLen >= combined.size) return null
            val iv = combined.copyOfRange(1, 1 + ivLen)
            val ciphertext = combined.copyOfRange(1 + ivLen, combined.size)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateMasterKey(), GCMParameterSpec(GCM_TAG_BITS, iv))
            return runCatching { String(cipher.doFinal(ciphertext), Charsets.UTF_8) }.getOrNull()
        }
    }

    override fun deleteSecret(alias: String) {
        val sanitized = sanitizeAlias(alias)
        synchronized(lock) {
            File(vaultDir, "$sanitized.enc").delete()
        }
    }

    override fun listAliases(): Set<String> = synchronized(lock) {
        vaultDir.listFiles()
            ?.filter { it.isFile && it.name.endsWith(".enc") }
            ?.map { it.name.removeSuffix(".enc") }
            ?.toSet()
            ?: emptySet()
    }

    override fun clearAll() {
        synchronized(lock) {
            vaultDir.listFiles()?.forEach { it.delete() }
        }
    }

    private fun getOrCreateMasterKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = keyStore.getKey(masterKeyAlias, null) as? SecretKey
        if (existing != null) return existing

        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val purposes = KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT

        // Prefer hardware StrongBox if available on API 28+, fall back cleanly to TEE Keystore.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val strongBoxKey = runCatching {
                val spec = KeyGenParameterSpec.Builder(masterKeyAlias, purposes)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256)
                    .setIsStrongBoxBacked(true)
                    .build()
                generator.init(spec)
                generator.generateKey()
            }.getOrNull()
            if (strongBoxKey != null) return strongBoxKey
        }

        val teeSpec = KeyGenParameterSpec.Builder(masterKeyAlias, purposes)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        generator.init(teeSpec)
        return generator.generateKey()
    }

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val GCM_TAG_BITS = 128

        fun sanitizeAlias(alias: String): String {
            val cleaned = alias.trim().replace(Regex("[^a-zA-Z0-9._-]"), "_")
            require(cleaned.isNotEmpty()) { "Secret alias must not be blank" }
            return cleaned
        }
    }
}

/**
 * AES-256-GCM in-memory SecretVault for deterministic JVM unit tests and ephemeral sessions.
 */
class InMemoryAesSecretVault : SecretVault {
    private val key: SecretKey = KeyGenerator.getInstance("AES").apply {
        init(256, SecureRandom())
    }.generateKey()

    private val entries = ConcurrentHashMap<String, ByteArray>()
    private val secureRandom = SecureRandom()

    override fun putSecret(alias: String, plaintext: String) {
        val sanitized = AndroidKeystoreSecretVault.sanitizeAlias(alias)
        val iv = ByteArray(12).also { secureRandom.nextBytes(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(128, iv))
        val ciphertext = cipher.doFinal(plaintext.toByteArray(Charsets.UTF_8))
        val packed = ByteArray(iv.size + ciphertext.size)
        System.arraycopy(iv, 0, packed, 0, iv.size)
        System.arraycopy(ciphertext, 0, packed, iv.size, ciphertext.size)
        entries[sanitized] = packed
    }

    override fun getSecret(alias: String): String? {
        val sanitized = AndroidKeystoreSecretVault.sanitizeAlias(alias)
        val packed = entries[sanitized] ?: return null
        if (packed.size <= 12) return null
        val iv = packed.copyOfRange(0, 12)
        val ciphertext = packed.copyOfRange(12, packed.size)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, iv))
        return String(cipher.doFinal(ciphertext), Charsets.UTF_8)
    }

    override fun deleteSecret(alias: String) {
        entries.remove(AndroidKeystoreSecretVault.sanitizeAlias(alias))
    }

    override fun listAliases(): Set<String> = entries.keys.toSet()

    override fun clearAll() {
        entries.clear()
    }
}
