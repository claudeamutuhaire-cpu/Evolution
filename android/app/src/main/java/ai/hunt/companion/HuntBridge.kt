package ai.hunt.companion

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.HttpURLConnection
import java.net.URL
import java.security.KeyStore
import java.security.SecureRandom
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

enum class ConnectionState {
    CONNECTED,
    DISCONNECTED,
    UNAVAILABLE,
}

sealed interface BridgeResult {
    data object Connected : BridgeResult
    data object Disconnected : BridgeResult
    data object Unavailable : BridgeResult
    data object Paired : BridgeResult
    data object Unpaired : BridgeResult
    data object TimedOut : BridgeResult
    data object MalformedResponse : BridgeResult
    data object AuthenticationFailed : BridgeResult
    data class MessageReceived(val reply: String) : BridgeResult
    data class Rejected(val message: String) : BridgeResult
    data class Failed(val cause: Exception) : BridgeResult
}

interface BridgeTokenStore {
    fun getToken(): String?
    fun saveToken(token: String)
    fun clear()
}

class AndroidBridgeTokenStore(context: Context) : BridgeTokenStore {
    private val preferences = context.getSharedPreferences("hunt_bridge", Context.MODE_PRIVATE)
    private val keyAlias = "hunt-bridge-token"

    override fun getToken(): String? {
        val encrypted = preferences.getString(TOKEN_KEY, null) ?: return null
        val stored = Base64.decode(encrypted, Base64.NO_WRAP)
        if (stored.size <= GCM_IV_LENGTH) throw IOException("Stored bridge credentials are invalid.")
        val iv = stored.copyOfRange(0, GCM_IV_LENGTH)
        val ciphertext = stored.copyOfRange(GCM_IV_LENGTH, stored.size)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(GCM_TAG_LENGTH_BITS, iv))
        return cipher.doFinal(ciphertext).toString(Charsets.UTF_8)
    }

    override fun saveToken(token: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val encrypted = cipher.iv + cipher.doFinal(token.toByteArray(Charsets.UTF_8))
        val encoded = Base64.encodeToString(encrypted, Base64.NO_WRAP)
        if (!preferences.edit().putString(TOKEN_KEY, encoded).commit()) {
            throw IOException("Bridge credentials could not be saved.")
        }
    }

    override fun clear() {
        if (!preferences.edit().remove(TOKEN_KEY).commit()) {
            throw IOException("Bridge credentials could not be cleared.")
        }
    }

    private fun key(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEY_STORE).apply { load(null) }
        val existing = keyStore.getKey(keyAlias, null) as? SecretKey
        if (existing != null) return existing
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEY_STORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                keyAlias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    companion object {
        private const val TOKEN_KEY = "encrypted_token"
        private const val ANDROID_KEY_STORE = "AndroidKeyStore"
        private const val GCM_IV_LENGTH = 12
        private const val GCM_TAG_LENGTH_BITS = 128
    }
}

class HttpHuntBridge(
    private val tokenStore: BridgeTokenStore,
    private val baseUrl: String = DEFAULT_BASE_URL,
) {
    private val state = AtomicReference(ConnectionState.UNAVAILABLE)
    private val executor = ThreadPoolExecutor(
        1,
        1,
        0L,
        TimeUnit.MILLISECONDS,
        ArrayBlockingQueue(1),
        { task -> Thread(task, "hunt-bridge").apply { isDaemon = true } },
        ThreadPoolExecutor.AbortPolicy(),
    )

    val connectionState: ConnectionState
        get() = state.get()

    fun checkConnection(onResult: (BridgeResult) -> Unit) {
        submit(onResult) {
            val token = tokenStore.getToken()
            if (token == null) {
                state.set(ConnectionState.UNAVAILABLE)
                return@submit BridgeResult.Unavailable
            }
            val response = request("/api/bridge/status", "GET", token)
            if (response.status == HttpURLConnection.HTTP_OK &&
                hasExactKeys(response.body, setOf("connected")) &&
                response.body.opt("connected") is Boolean &&
                response.body.getBoolean("connected")
            ) {
                state.set(ConnectionState.CONNECTED)
                BridgeResult.Connected
            } else if (response.status == HttpURLConnection.HTTP_OK) {
                throw MalformedBridgeResponseException()
            } else {
                rejectOrFail(response, "Termux core connection check failed.", clearOnUnauthorized = true)
            }
        }
    }

    fun pair(pairingCode: String, onResult: (BridgeResult) -> Unit) {
        if (!pairingCode.matches(Regex("[0-9]{8}"))) {
            onResult(BridgeResult.Rejected("Enter the 8-digit code shown in Termux."))
            return
        }
        submit(onResult) {
            val tokenBytes = ByteArray(TOKEN_BYTE_LENGTH).also(SecureRandom()::nextBytes)
            val token = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(tokenBytes)
            val body = JSONObject().put("code", pairingCode).put("token", token)
            val response = request("/api/bridge/pair", "POST", body = body)
            if (response.status == HttpURLConnection.HTTP_OK &&
                hasExactKeys(response.body, setOf("paired")) &&
                response.body.opt("paired") is Boolean &&
                response.body.getBoolean("paired")
            ) {
                tokenStore.saveToken(token)
                state.set(ConnectionState.CONNECTED)
                BridgeResult.Paired
            } else if (response.status == HttpURLConnection.HTTP_OK) {
                throw MalformedBridgeResponseException()
            } else {
                rejectOrFail(response, "Pairing failed.")
            }
        }
    }

    fun sendMessage(text: String, onResult: (BridgeResult) -> Unit) {
        if (text.isBlank() || text.length > MAX_MESSAGE_LENGTH) {
            onResult(BridgeResult.Rejected("Message must contain 1 to 4,000 characters."))
            return
        }
        submit(onResult) {
            val token = tokenStore.getToken()
            if (token == null) {
                state.set(ConnectionState.UNAVAILABLE)
                return@submit BridgeResult.Unavailable
            }
            val response = request(
                "/api/bridge/message",
                "POST",
                token,
                JSONObject().put("message", text),
            )
            if (response.status == HttpURLConnection.HTTP_OK) {
                if (
                    !hasExactKeys(response.body, setOf("reply", "mode", "intent", "provider")) ||
                    response.body.opt("reply") !is String ||
                    response.body.opt("mode") !is String ||
                    response.body.opt("intent") !is String ||
                    response.body.opt("provider") !is String
                ) {
                    throw MalformedBridgeResponseException()
                }
                state.set(ConnectionState.CONNECTED)
                BridgeResult.MessageReceived(response.body.getString("reply"))
            } else {
                rejectOrFail(response, "Message delivery failed.", clearOnUnauthorized = true)
            }
        }
    }

    fun revokePairing(onResult: (BridgeResult) -> Unit) {
        submit(onResult) {
            val token = tokenStore.getToken()
            if (token == null) {
                state.set(ConnectionState.UNAVAILABLE)
                return@submit BridgeResult.Unavailable
            }
            val response = request("/api/bridge/revoke", "POST", token)
            if (response.status == HttpURLConnection.HTTP_OK &&
                hasExactKeys(response.body, setOf("revoked", "restart_required")) &&
                response.body.opt("revoked") is Boolean &&
                response.body.opt("restart_required") is Boolean &&
                response.body.getBoolean("revoked") &&
                response.body.getBoolean("restart_required")
            ) {
                tokenStore.clear()
                state.set(ConnectionState.UNAVAILABLE)
                BridgeResult.Unpaired
            } else if (response.status == HttpURLConnection.HTTP_OK) {
                throw MalformedBridgeResponseException()
            } else {
                rejectOrFail(response, "Pairing revocation failed.", clearOnUnauthorized = true)
            }
        }
    }

    fun close() {
        executor.shutdownNow()
    }

    private fun hasExactKeys(body: JSONObject, expected: Set<String>): Boolean {
        val actual = mutableSetOf<String>()
        val keys = body.keys()
        while (keys.hasNext()) actual.add(keys.next())
        return actual == expected
    }

    private fun rejectOrFail(
        response: HttpResponse,
        fallback: String,
        clearOnUnauthorized: Boolean = false,
    ): BridgeResult {
        val message = response.body.optString("error").takeIf { it.isNotBlank() } ?: fallback
        if (response.status == HttpURLConnection.HTTP_UNAUTHORIZED) {
            if (clearOnUnauthorized) {
                tokenStore.clear()
                state.set(ConnectionState.UNAVAILABLE)
                return BridgeResult.AuthenticationFailed
            }
            return BridgeResult.Rejected(message)
        }
        if (response.status == HttpURLConnection.HTTP_GATEWAY_TIMEOUT) {
            state.set(ConnectionState.DISCONNECTED)
            return BridgeResult.TimedOut
        }
        if (response.status in 400..499) return BridgeResult.Rejected(message)
        state.set(ConnectionState.DISCONNECTED)
        return BridgeResult.Failed(IOException(message))
    }

    private fun request(
        path: String,
        method: String,
        token: String? = null,
        body: JSONObject? = null,
    ): HttpResponse {
        val connection = (URL(baseUrl + path).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = CONNECT_TIMEOUT_MILLIS
            readTimeout = READ_TIMEOUT_MILLIS
            instanceFollowRedirects = false
            setRequestProperty("Accept", "application/json")
            if (token != null) setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
        }
        try {
            if (body != null) {
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = stream?.use(::readBounded) ?: ""
            val response = try {
                JSONObject(responseText)
            } catch (exception: Exception) {
                if (status in 200..299) throw MalformedBridgeResponseException(exception)
                JSONObject()
            }
            return HttpResponse(status, response)
        } finally {
            connection.disconnect()
        }
    }

    private fun readBounded(stream: java.io.InputStream): String {
        val output = ByteArrayOutputStream()
        val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
        var total = 0
        while (true) {
            val count = stream.read(buffer)
            if (count < 0) break
            total += count
            if (total > MAX_RESPONSE_BYTES) throw IOException("Termux response exceeded the size limit.")
            output.write(buffer, 0, count)
        }
        return output.toString(Charsets.UTF_8.name())
    }

    private fun submit(onResult: (BridgeResult) -> Unit, operation: () -> BridgeResult) {
        try {
            executor.execute {
                val result = try {
                    operation()
                } catch (_: SocketTimeoutException) {
                    state.set(ConnectionState.DISCONNECTED)
                    BridgeResult.TimedOut
                } catch (_: MalformedBridgeResponseException) {
                    state.set(ConnectionState.DISCONNECTED)
                    BridgeResult.MalformedResponse
                } catch (exception: Exception) {
                    state.set(ConnectionState.DISCONNECTED)
                    if (exception is IOException) {
                        BridgeResult.Disconnected
                    } else {
                        BridgeResult.Failed(exception)
                    }
                }
                onResult(result)
            }
        } catch (exception: RejectedExecutionException) {
            onResult(BridgeResult.Failed(IOException("Bridge is busy; try again shortly.", exception)))
        }
    }

    private data class HttpResponse(val status: Int, val body: JSONObject)
    private class MalformedBridgeResponseException(cause: Throwable? = null) : Exception(cause)

    companion object {
        const val DEFAULT_BASE_URL = "http://127.0.0.1:8765"
        private const val TOKEN_BYTE_LENGTH = 32
        private const val MAX_MESSAGE_LENGTH = 4000
        private const val MAX_RESPONSE_BYTES = 64 * 1024
        private const val CONNECT_TIMEOUT_MILLIS = 1500
        private const val READ_TIMEOUT_MILLIS = 10_000
    }
}
