package ai.hunt.companion

import com.sun.net.httpserver.HttpServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.nio.charset.StandardCharsets
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class HttpHuntBridgeTest {
    private lateinit var server: HttpServer
    private lateinit var tokenStore: MemoryTokenStore
    private val observedRequests = mutableListOf<Pair<String, JSONObject>>()
    private var statusCode = 200
    private var statusBody = JSONObject().put("connected", true)
    private var messageCode = 200
    private var messageBody = JSONObject()
        .put("reply", "Hey. Running locally.")
        .put("mode", "rules")
        .put("intent", "conversation")
        .put("provider", "offline")

    @Before
    fun setUp() {
        tokenStore = MemoryTokenStore()
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/bridge/pair") { exchange ->
            val body = JSONObject(String(exchange.requestBody.readBytes(), StandardCharsets.UTF_8))
            synchronized(observedRequests) { observedRequests += "" to body }
            writeJson(exchange, 200, JSONObject().put("paired", true))
        }
        server.createContext("/api/bridge/status") { exchange ->
            synchronized(observedRequests) {
                observedRequests += exchange.requestHeaders.getFirst("Authorization").orEmpty() to JSONObject()
            }
            writeJson(exchange, statusCode, statusBody)
        }
        server.createContext("/api/bridge/message") { exchange ->
            val body = JSONObject(String(exchange.requestBody.readBytes(), StandardCharsets.UTF_8))
            synchronized(observedRequests) {
                observedRequests += exchange.requestHeaders.getFirst("Authorization").orEmpty() to body
            }
            writeJson(exchange, messageCode, messageBody)
        }
        server.createContext("/api/bridge/revoke") { exchange ->
            synchronized(observedRequests) {
                observedRequests += exchange.requestHeaders.getFirst("Authorization").orEmpty() to JSONObject()
            }
            writeJson(
                exchange,
                200,
                JSONObject().put("revoked", true).put("restart_required", true),
            )
        }
        server.start()
    }

    @After
    fun tearDown() {
        server.stop(0)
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
        assertEquals(setOf("code", "token"), pairRequest.keySet())
        assertEquals("Bearer $token", requests[1].first)
        assertEquals("Bearer $token", requests[2].first)
        assertEquals(setOf("message"), requests[2].second.keySet())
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

    private fun baseUrl() = "http://127.0.0.1:${server.address.port}"

    private fun writeJson(
        exchange: com.sun.net.httpserver.HttpExchange,
        status: Int,
        body: JSONObject,
    ) {
        val bytes = body.toString().toByteArray(StandardCharsets.UTF_8)
        exchange.responseHeaders.add("Content-Type", "application/json")
        exchange.sendResponseHeaders(status, bytes.size.toLong())
        exchange.responseBody.use { it.write(bytes) }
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
