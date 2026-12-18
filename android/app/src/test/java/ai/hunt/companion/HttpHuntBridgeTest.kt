package ai.hunt.companion

import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.nio.charset.StandardCharsets
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class HttpHuntBridgeTest {
    private lateinit var server: ServerSocket
    private lateinit var serverThread: Thread
    private lateinit var tokenStore: MemoryTokenStore
    private val observedRequests = mutableListOf<Pair<String, JSONObject>>()
    @Volatile
    private var statusCode = 200
    @Volatile
    private var statusBody = JSONObject().put("connected", true)
    @Volatile
    private var messageCode = 200
    @Volatile
    private var messageBody = JSONObject()
        .put("reply", "Hey. Running locally.")
        .put("mode", "rules")
        .put("intent", "conversation")
        .put("provider", "offline")

    @Before
    fun setUp() {
        tokenStore = MemoryTokenStore()
        server = ServerSocket(0, 0, InetAddress.getByName("127.0.0.1"))
        serverThread = Thread {
            while (!server.isClosed) {
                try {
                    server.accept().use(::serveRequest)
                } catch (_: SocketException) {
                    return@Thread
                }
            }
        }.apply {
            isDaemon = true
            start()
        }
    }

    @After
    fun tearDown() {
        server.close()
        serverThread.join(1000)
    }

    @Test
    fun pairingStatusAndMessageExchangeUseOnlyAuthenticatedMessageApi() {
        val bridge = HttpHuntBridge(tokenStore, baseUrl())
        assertEquals(BridgeResult.Paired, awaitResult { bridge.pair("12345678", it) })
        assertEquals(ConnectionState.CONNECTED, bridge.connectionState)
        assertEquals(BridgeResult.Connected, awaitResult { bridge.checkConnection(it) })
        val result = awaitResult { bridge.sendMessage("hello from Android", it) }
        assertEquals(BridgeResult.MessageReceived("Hey. Running locally."), result)

        val requests = synchronized(observedRequests) { observedRequests.toList() }
        val pairRequest = requests.first().second
        assertEquals("12345678", pairRequest.getString("code"))
        val token = pairRequest.getString("token")
        assertEquals(43, token.length)
        assertEquals(setOf("code", "token"), jsonKeys(pairRequest))
        assertEquals("Bearer $token", requests[1].first)
        assertEquals("Bearer $token", requests[2].first)
        assertEquals(setOf("message"), jsonKeys(requests[2].second))
        assertEquals("hello from Android", requests[2].second.getString("message"))
        assertEquals(token, tokenStore.getToken())
        bridge.close()
    }

    @Test
    fun unavailableCoreIsReportedAsDisconnected() {
        val port = ServerSocket(0).use { it.localPort }
        tokenStore.saveToken("stored-token")
        val bridge = HttpHuntBridge(tokenStore, "http://127.0.0.1:$port")

        assertEquals(BridgeResult.Disconnected, awaitResult { bridge.checkConnection(it) })
        assertEquals(ConnectionState.DISCONNECTED, bridge.connectionState)
        bridge.close()
    }

    @Test
    fun missingCredentialsAreReportedAsUnavailable() {
        val bridge = HttpHuntBridge(tokenStore, baseUrl())

        assertEquals(BridgeResult.Unavailable, awaitResult { bridge.checkConnection(it) })
        bridge.close()
    }

    @Test
    fun authenticationFailureClearsStoredCredentials() {
        tokenStore.saveToken("stored-token")
        statusCode = 401
        statusBody = JSONObject().put("error", "invalid token")
        val bridge = HttpHuntBridge(tokenStore, baseUrl())

        assertEquals(BridgeResult.AuthenticationFailed, awaitResult { bridge.checkConnection(it) })
        assertNull(tokenStore.getToken())
        assertEquals(ConnectionState.UNAVAILABLE, bridge.connectionState)
        bridge.close()
    }

    @Test
    fun malformedSuccessResponseIsDistinctFromDisconnection() {
        tokenStore.saveToken("stored-token")
        statusBody = JSONObject().put("connected", "yes")
        val bridge = HttpHuntBridge(tokenStore, baseUrl())

        assertEquals(BridgeResult.MalformedResponse, awaitResult { bridge.checkConnection(it) })
        assertEquals(ConnectionState.DISCONNECTED, bridge.connectionState)
        bridge.close()
    }

    @Test
    fun serverTimeoutIsMappedDistinctly() {
        tokenStore.saveToken("stored-token")
        messageCode = 504
        messageBody = JSONObject().put("error", "timed out")
        val bridge = HttpHuntBridge(tokenStore, baseUrl())

        assertEquals(BridgeResult.TimedOut, awaitResult { bridge.sendMessage("hello", it) })
        assertEquals(ConnectionState.DISCONNECTED, bridge.connectionState)
        bridge.close()
    }

    @Test
    fun revocationClearsLocalToken() {
        tokenStore.saveToken("stored-token")
        val bridge = HttpHuntBridge(tokenStore, baseUrl())

        assertEquals(BridgeResult.Unpaired, awaitResult { bridge.revokePairing(it) })
        assertNull(tokenStore.getToken())
        assertEquals(ConnectionState.UNAVAILABLE, bridge.connectionState)
        bridge.close()
    }

    private fun baseUrl() = "http://127.0.0.1:${server.localPort}"

    private fun jsonKeys(body: JSONObject): Set<String> {
        val keys = mutableSetOf<String>()
        val iterator = body.keys()
        while (iterator.hasNext()) keys.add(iterator.next())
        return keys
    }

    private fun serveRequest(socket: Socket) {
        val reader = BufferedReader(InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8))
        val requestLine = reader.readLine().orEmpty()
        val path = requestLine.split(" ").getOrNull(1).orEmpty()
        val headers = mutableMapOf<String, String>()
        while (true) {
            val line = reader.readLine() ?: break
            if (line.isEmpty()) break
            val separator = line.indexOf(':')
            if (separator > 0) {
                headers[line.substring(0, separator).trim().lowercase()] =
                    line.substring(separator + 1).trim()
            }
        }
        val bodyLength = headers["content-length"]?.toIntOrNull() ?: 0
        val bodyChars = CharArray(bodyLength)
        var bodyRead = 0
        while (bodyRead < bodyLength) {
            val count = reader.read(bodyChars, bodyRead, bodyLength - bodyRead)
            if (count < 0) break
            bodyRead += count
        }
        val body = if (bodyRead == 0) JSONObject() else JSONObject(String(bodyChars, 0, bodyRead))
        val authorization = headers["authorization"].orEmpty()
        val (status, response, observedBody) = when (path) {
            "/api/bridge/pair" -> Triple(200, JSONObject().put("paired", true), body)
            "/api/bridge/status" -> Triple(statusCode, statusBody, JSONObject())
            "/api/bridge/message" -> Triple(messageCode, messageBody, body)
            "/api/bridge/revoke" -> Triple(
                200,
                JSONObject().put("revoked", true).put("restart_required", true),
                JSONObject(),
            )
            else -> Triple(404, JSONObject().put("error", "not found"), JSONObject())
        }
        synchronized(observedRequests) {
            observedRequests += (if (path.endsWith("/pair")) "" else authorization) to observedBody
        }
        writeJson(socket, status, response)
    }

    private fun writeJson(socket: Socket, status: Int, body: JSONObject) {
        val bytes = body.toString().toByteArray(StandardCharsets.UTF_8)
        val reason = when (status) {
            200 -> "OK"
            401 -> "Unauthorized"
            504 -> "Gateway Timeout"
            else -> "Error"
        }
        val headers = "HTTP/1.1 $status $reason\r\n" +
            "Content-Type: application/json\r\n" +
            "Content-Length: ${bytes.size}\r\n" +
            "Connection: close\r\n\r\n"
        socket.getOutputStream().use { output ->
            output.write(headers.toByteArray(StandardCharsets.US_ASCII))
            output.write(bytes)
        }
    }

    private fun awaitResult(action: ((BridgeResult) -> Unit) -> Unit): BridgeResult {
        val latch = CountDownLatch(1)
        var result: BridgeResult? = null
        action {
            result = it
            latch.countDown()
        }
        assertTrue("Bridge callback timed out.", latch.await(12, TimeUnit.SECONDS))
        return requireNotNull(result)
    }

    private class MemoryTokenStore : BridgeTokenStore {
        private var token: String? = null

        override fun getToken() = token
        override fun saveToken(token: String) {
            this.token = token
        }

        override fun clear() {
            token = null
        }
    }
}
