package ai.hunt.companion

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Typeface
import android.os.Bundle
import android.speech.RecognizerIntent
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.content.Context
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import android.graphics.drawable.GradientDrawable
import android.app.AlertDialog

class MainActivity : Activity() {
    private lateinit var bridge: HttpHuntBridge
    private lateinit var messageInput: EditText
    private lateinit var connectionText: TextView
    private lateinit var pairingInput: EditText
    private val speechRequestCode = 41

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        bridge = HttpHuntBridge(AndroidBridgeTokenStore(this))
        window.statusBarColor = getColor(R.color.navy)
        window.navigationBarColor = getColor(R.color.navy)
        setContentView(createScreen())
        handleIncomingIntent(intent)
        renderConnectionState()
        bridge.checkConnection { result ->
            runOnUiThread {
                if (!isFinishing && !isDestroyed) {
                    if (result == BridgeResult.Connected) {
                        renderConnectionState(ConnectionState.CONNECTED)
                    } else {
                        renderConnectionState(bridge.connectionState)
                    }
                    showBridgeFeedback(result)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun createScreen(): View {
        val scroll = ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.navy))
            isFillViewport = true
        }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(28), dp(24), dp(24))
        }

        val brand = TextView(this).apply {
            text = getString(R.string.brand_title)
            setTextColor(getColor(R.color.gold))
            textSize = 28f
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            letterSpacing = 0.08f
        }
        content.addView(brand)
        content.addView(label(getString(R.string.brand_subtitle)).apply {
            setPadding(0, dp(4), 0, dp(24))
        })

        val statusCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = rounded(getColor(R.color.navy_surface), 18)
            setPadding(dp(18), dp(16), dp(18), dp(16))
        }
        statusCard.addView(label(getString(R.string.connection_label)))
        connectionText = TextView(this).apply {
            textSize = 16f
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setPadding(0, dp(8), 0, dp(4))
        }
        statusCard.addView(connectionText)
        statusCard.addView(label(getString(R.string.connection_help)))
        content.addView(statusCard, marginParams(bottom = 26))

        pairingInput = EditText(this).apply {
            hint = getString(R.string.pairing_code_hint)
            setHintTextColor(getColor(R.color.text_secondary))
            setTextColor(getColor(R.color.text_primary))
            textSize = 16f
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setSingleLine(true)
            filters = arrayOf(android.text.InputFilter.LengthFilter(8))
            setPadding(dp(16), dp(12), dp(16), dp(12))
            background = rounded(getColor(R.color.navy_field), 14)
        }
        content.addView(pairingInput, marginParams(bottom = 10))
        content.addView(button(getString(R.string.pair_action), filled = false).apply {
            setOnClickListener { pairBridge() }
        }, marginParams(bottom = 24))
        content.addView(button(getString(R.string.unpair_action), filled = false).apply {
            setOnClickListener { confirmRevokePairing() }
        }, marginParams(bottom = 24))

        content.addView(TextView(this).apply {
            text = getString(R.string.welcome_title)
            textSize = 24f
            setTextColor(getColor(R.color.text_primary))
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setLineSpacing(dp(2).toFloat(), 1f)
        }, marginParams(bottom = 10))
        content.addView(TextView(this).apply {
            text = getString(R.string.welcome_body)
            textSize = 15f
            setTextColor(getColor(R.color.text_secondary))
            setLineSpacing(dp(4).toFloat(), 1f)
        }, marginParams(bottom = 26))

        messageInput = EditText(this).apply {
            hint = getString(R.string.input_hint)
            setHintTextColor(getColor(R.color.text_secondary))
            setTextColor(getColor(R.color.text_primary))
            textSize = 16f
            gravity = Gravity.TOP or Gravity.START
            minLines = 4
            maxLines = 8
            setPadding(dp(16), dp(14), dp(16), dp(14))
            background = rounded(getColor(R.color.navy_field), 14)
            setSingleLine(false)
        }
        content.addView(messageInput, marginParams(bottom = 12))

        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val voiceButton = button(getString(R.string.voice_action), filled = false).apply {
            setOnClickListener { startSpeechRecognition() }
        }
        actions.addView(voiceButton, LinearLayout.LayoutParams(0, dp(52), 1f))
        val sendButton = button(getString(R.string.send_action), filled = true).apply {
            setOnClickListener { sendMessage() }
        }
        actions.addView(sendButton, LinearLayout.LayoutParams(0, dp(52), 1f).apply {
            marginStart = dp(10)
        })
        content.addView(actions)

        scroll.addView(content)
        return scroll
    }

    private fun handleIncomingIntent(incoming: Intent?) {
        if (incoming?.action != Intent.ACTION_SEND ||
            incoming.type?.startsWith("text/") != true
        ) return
        val sharedText = incoming.getCharSequenceExtra(Intent.EXTRA_TEXT)
            ?.toString()
            ?.take(MAX_INPUT_LENGTH)
            ?: return
        messageInput.setText(sharedText)
        messageInput.setSelection(messageInput.text.length)
    }

    private fun startSpeechRecognition() {
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(
                RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM,
            )
            putExtra(RecognizerIntent.EXTRA_PROMPT, getString(R.string.voice_action))
        }
        try {
            startActivityForResult(intent, speechRequestCode)
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, R.string.voice_unavailable, Toast.LENGTH_LONG).show()
        }
    }

    @Deprecated("Android speech recognition returns its result through this activity callback.")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != speechRequestCode || resultCode != RESULT_OK) return
        val recognized = data
            ?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            ?.firstOrNull()
        if (recognized.isNullOrBlank()) {
            Toast.makeText(this, R.string.voice_failed, Toast.LENGTH_SHORT).show()
            return
        }
        messageInput.setText(recognized.take(MAX_INPUT_LENGTH))
        messageInput.setSelection(messageInput.text.length)
    }

    private fun sendMessage() {
        val text = messageInput.text.toString().trim()
        if (text.isEmpty()) {
            Toast.makeText(this, R.string.empty_message, Toast.LENGTH_SHORT).show()
            return
        }
        bridge.sendMessage(text) { result ->
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                renderConnectionState(bridge.connectionState)
                when (result) {
                    is BridgeResult.MessageReceived -> AlertDialog.Builder(this)
                        .setTitle(R.string.brand_title)
                        .setMessage(result.reply)
                        .setPositiveButton(android.R.string.ok, null)
                        .show()
                    BridgeResult.Disconnected ->
                        Toast.makeText(this, R.string.bridge_disconnected, Toast.LENGTH_LONG).show()
                    BridgeResult.Unavailable ->
                        Toast.makeText(this, R.string.bridge_unavailable, Toast.LENGTH_LONG).show()
                    BridgeResult.TimedOut ->
                        Toast.makeText(this, R.string.bridge_timeout, Toast.LENGTH_LONG).show()
                    BridgeResult.MalformedResponse ->
                        Toast.makeText(this, R.string.bridge_malformed, Toast.LENGTH_LONG).show()
                    BridgeResult.AuthenticationFailed ->
                        Toast.makeText(this, R.string.bridge_auth_failed, Toast.LENGTH_LONG).show()
                    is BridgeResult.Rejected ->
                        Toast.makeText(this, result.message, Toast.LENGTH_LONG).show()
                    is BridgeResult.Failed ->
                        Toast.makeText(this, R.string.bridge_error, Toast.LENGTH_LONG).show()
                    BridgeResult.Connected, BridgeResult.Paired, BridgeResult.Unpaired -> Unit
                }
            }
        }
        hideKeyboard()
    }

    private fun pairBridge() {
        val code = pairingInput.text.toString().trim()
        bridge.pair(code) { result ->
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                renderConnectionState(bridge.connectionState)
                val message = when (result) {
                    BridgeResult.Paired -> R.string.bridge_paired
                    BridgeResult.Disconnected -> R.string.bridge_disconnected
                    BridgeResult.Unavailable -> R.string.bridge_unavailable
                    BridgeResult.TimedOut -> R.string.bridge_timeout
                    BridgeResult.MalformedResponse -> R.string.bridge_malformed
                    BridgeResult.AuthenticationFailed -> R.string.bridge_auth_failed
                    is BridgeResult.Rejected -> {
                        Toast.makeText(this, result.message, Toast.LENGTH_LONG).show()
                        return@runOnUiThread
                    }
                    is BridgeResult.Failed -> R.string.bridge_error
                    BridgeResult.Connected, BridgeResult.Unpaired -> R.string.bridge_paired
                    is BridgeResult.MessageReceived -> R.string.bridge_paired
                }
                Toast.makeText(this, message, Toast.LENGTH_LONG).show()
                if (result == BridgeResult.Paired) pairingInput.text.clear()
            }
        }
        hideKeyboard()
    }

    private fun confirmRevokePairing() {
        AlertDialog.Builder(this)
            .setTitle(R.string.unpair_action)
            .setMessage(R.string.bridge_revoke_confirmation)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.unpair_action) { _, _ ->
                bridge.revokePairing { result ->
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        renderConnectionState(bridge.connectionState)
                        val message = when (result) {
                            BridgeResult.Unpaired -> R.string.bridge_unpaired
                            BridgeResult.Unavailable -> R.string.bridge_unavailable
                            BridgeResult.TimedOut -> R.string.bridge_timeout
                            BridgeResult.MalformedResponse -> R.string.bridge_malformed
                            BridgeResult.AuthenticationFailed -> R.string.bridge_auth_failed
                            BridgeResult.Disconnected -> R.string.bridge_disconnected
                            is BridgeResult.Rejected -> {
                                Toast.makeText(this, result.message, Toast.LENGTH_LONG).show()
                                return@runOnUiThread
                            }
                            is BridgeResult.Failed -> R.string.bridge_error
                            BridgeResult.Connected, BridgeResult.Paired,
                            is BridgeResult.MessageReceived -> R.string.bridge_error
                        }
                        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
                    }
                }
            }
            .show()
    }

    private fun showBridgeFeedback(result: BridgeResult) {
        val message = when (result) {
            BridgeResult.TimedOut -> R.string.bridge_timeout
            BridgeResult.MalformedResponse -> R.string.bridge_malformed
            BridgeResult.AuthenticationFailed -> R.string.bridge_auth_failed
            is BridgeResult.Failed -> R.string.bridge_error
            else -> return
        }
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
    }

    private fun renderConnectionState() {
        renderConnectionState(bridge.connectionState)
    }

    private fun renderConnectionState(state: ConnectionState) {
        val (text, color) = when (state) {
            ConnectionState.CONNECTED ->
                getString(R.string.connection_connected) to R.color.state_connected
            ConnectionState.DISCONNECTED ->
                getString(R.string.connection_disconnected) to R.color.state_disconnected
            ConnectionState.UNAVAILABLE ->
                getString(R.string.connection_unavailable) to R.color.state_unavailable
        }
        connectionText.text = "●  $text"
        connectionText.setTextColor(getColor(color))
    }

    private fun hideKeyboard() {
        (getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager)
            ?.hideSoftInputFromWindow(currentFocus?.windowToken, 0)
    }

    private fun label(text: String) = TextView(this).apply {
        this.text = text
        textSize = 12f
        setTextColor(getColor(R.color.text_secondary))
    }

    private fun button(text: String, filled: Boolean) = Button(this).apply {
        this.text = text
        isAllCaps = false
        textSize = 14f
        typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        setTextColor(getColor(if (filled) R.color.navy else R.color.gold))
        background = rounded(
            getColor(if (filled) R.color.gold else R.color.navy_surface),
            14,
        )
        stateListAnimator = null
    }

    private fun rounded(color: Int, radiusDp: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(radiusDp).toFloat()
    }

    private fun marginParams(bottom: Int = 0) =
        LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply {
            if (bottom > 0) bottomMargin = dp(bottom)
        }

    private fun dp(value: Int): Int =
        (value * resources.displayMetrics.density).toInt()

    override fun onDestroy() {
        bridge.close()
        super.onDestroy()
    }

    companion object {
        private const val MAX_INPUT_LENGTH = 4_000
    }
}
