package uk.co.jmuk.beni.onboarding

import org.bouncycastle.crypto.agreement.X25519Agreement
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PublicKeyParameters
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * The crypto primitives the pairing needs, matching beni_secure_session.py exactly: X25519 (BouncyCastle, since
 * the JCA X25519 provider only arrives at API 33 and we target 26), and HKDF-SHA256 / AES-256-GCM / SHA-256 /
 * HMAC-SHA256 via the standard JCA (present on every Android and the JVM).
 */
object Crypto {
    private val rng = SecureRandom()

    fun random(n: Int): ByteArray = ByteArray(n).also { rng.nextBytes(it) }

    fun x25519New(): Pair<ByteArray, ByteArray> {
        val p = X25519PrivateKeyParameters(rng)
        return p.encoded to p.generatePublicKey().encoded
    }
    fun x25519Pub(priv: ByteArray): ByteArray = X25519PrivateKeyParameters(priv, 0).generatePublicKey().encoded
    fun x25519Shared(priv: ByteArray, peerPub: ByteArray): ByteArray {
        val a = X25519Agreement()
        a.init(X25519PrivateKeyParameters(priv, 0))
        val out = ByteArray(a.agreementSize)
        a.calculateAgreement(X25519PublicKeyParameters(peerPub, 0), out, 0)
        return out
    }

    fun sha256(vararg parts: ByteArray): ByteArray {
        val md = MessageDigest.getInstance("SHA-256")
        parts.forEach { md.update(it) }
        return md.digest()
    }

    private fun hmac(key: ByteArray, data: ByteArray): ByteArray {
        val m = Mac.getInstance("HmacSHA256")
        m.init(SecretKeySpec(key, "HmacSHA256"))
        return m.doFinal(data)
    }

    /** HKDF-SHA256 (extract then expand), as in the reference's hkdf_sha256. */
    fun hkdfSha256(ikm: ByteArray, salt: ByteArray, info: ByteArray, n: Int = 32): ByteArray {
        val prk = hmac(salt, ikm)
        val out = ByteArray(n)
        var t = ByteArray(0)
        var filled = 0
        var i = 1
        while (filled < n) {
            t = hmac(prk, t + info + byteArrayOf(i.toByte()))
            val take = minOf(t.size, n - filled)
            System.arraycopy(t, 0, out, filled, take)
            filled += take
            i++
        }
        return out
    }

    fun aesGcmSeal(key: ByteArray, nonce: ByteArray, plain: ByteArray, aad: ByteArray): ByteArray {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        c.updateAAD(aad)
        return c.doFinal(plain) // ciphertext || 16-byte tag
    }
    fun aesGcmOpen(key: ByteArray, nonce: ByteArray, ctAndTag: ByteArray, aad: ByteArray): ByteArray {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        c.updateAAD(aad)
        return c.doFinal(ctAndTag)
    }

    fun ct(a: ByteArray, b: ByteArray): Boolean = MessageDigest.isEqual(a, b)
}
