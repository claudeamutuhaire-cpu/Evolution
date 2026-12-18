package ai.hunt.companion

enum class ConnectionState {
        CONNECTED,
            DISCONNECTED,
                UNAVAILABLE,
}

sealed interface BridgeResult {
        data object Sent : BridgeResult
            data object Disconnected : BridgeResult
                data object Unavailable : BridgeResult
                    data class Failed(val cause: Exception) : BridgeResult
}

/**
 * Narrow, message-only boundary to the Python core.
  *
   * Implementations must not execute shell input, expose the Python API to the LAN,
    * or forward private memory to a cloud provider.
     */
     interface HuntBridge {
            val connectionState: ConnectionState
                fun sendMessage(text: String, onResult: (BridgeResult) -> Unit)
     }

     /**
      * The transport is intentionally absent until a safe Termux integration is defined.
       */
       class UnavailableHuntBridge : HuntBridge {
            override val connectionState = ConnectionState.UNAVAILABLE

                override fun sendMessage(text: String, onResult: (BridgeResult) -> Unit) {
                            onResult(BridgeResult.Unavailable)
                }
       }
       
                }
}