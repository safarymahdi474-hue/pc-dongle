package io.phonedongle

import android.app.Activity
import android.media.*
import android.os.Bundle
import android.view.*
import android.widget.TextView
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.Executors
import kotlin.concurrent.thread

class MainActivity : Activity() {
    private val sender = Executors.newSingleThreadExecutor()
    @Volatile private var out: OutputStream? = null
    private var server: ServerSocket? = null
    private lateinit var label: TextView

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        label = TextView(this).apply {
            textSize = 20f
            gravity = Gravity.CENTER
            text = "Waiting for PC...\nTap to capture the mouse"
            isFocusable = true
            isFocusableInTouchMode = true
            setOnClickListener { requestFocus(); requestPointerCapture() }
            setOnCapturedPointerListener { _, e -> onMouse(e); true }
        }
        setContentView(label)
        label.requestFocus()
        thread { serve() }
    }

    private fun serve() = runCatching {
        val srv = ServerSocket(27183, 1, InetAddress.getByName("127.0.0.1"))
        server = srv
        while (!srv.isClosed) {
            runCatching {
                srv.accept().use { s ->
                    s.getOutputStream().write("HELLO\n".toByteArray())
                    out = s.getOutputStream()
                    status("Connected")
                    play(s.getInputStream())
                }
            }
            out = null
            status("Waiting for PC...")
        }
    }

    private fun play(input: java.io.InputStream) {
        val format = AudioFormat.Builder().setSampleRate(48000)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO).build()
        val min = AudioTrack.getMinBufferSize(48000,
            AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT)
        val track = AudioTrack.Builder().setAudioFormat(format)
            .setBufferSizeInBytes(min * 2)
            .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY).build()
        try {
            track.play()
            val buf = ByteArray(1920)
            var filled = 0
            while (true) {
                val n = input.read(buf, filled, buf.size - filled)
                if (n < 0) break
                filled += n
                if (filled == buf.size) { track.write(buf, 0, filled); filled = 0 }
            }
        } finally {
            track.release()
        }
    }

    private fun status(t: String) = runOnUiThread { label.text = "$t\nTap to capture the mouse" }

    private fun send(line: String) {
        sender.execute { runCatching { out?.write("$line\n".toByteArray()) } }
    }

    override fun dispatchKeyEvent(e: KeyEvent): Boolean {
        // Leave the phone's own buttons alone
        if (e.device?.isVirtual != false || e.keyCode in intArrayOf(
                KeyEvent.KEYCODE_VOLUME_UP, KeyEvent.KEYCODE_VOLUME_DOWN, KeyEvent.KEYCODE_POWER))
            return super.dispatchKeyEvent(e)
        val down = if (e.action == KeyEvent.ACTION_DOWN) 1 else 0
        val pad = e.isFromSource(InputDevice.SOURCE_GAMEPAD) && KeyEvent.isGamepadButton(e.keyCode)
        send("${if (pad) "g" else "k"} ${e.keyCode} $down")
        return true
    }

    override fun dispatchGenericMotionEvent(e: MotionEvent): Boolean {
        if (!e.isFromSource(InputDevice.SOURCE_JOYSTICK)) return super.dispatchGenericMotionEvent(e)
        val v = { a: Int -> e.getAxisValue(a) }
        val lt = maxOf(v(MotionEvent.AXIS_LTRIGGER), v(MotionEvent.AXIS_BRAKE))
        val rt = maxOf(v(MotionEvent.AXIS_RTRIGGER), v(MotionEvent.AXIS_GAS))
        send("a ${v(MotionEvent.AXIS_X)} ${v(MotionEvent.AXIS_Y)} ${v(MotionEvent.AXIS_Z)} " +
             "${v(MotionEvent.AXIS_RZ)} $lt $rt ${v(MotionEvent.AXIS_HAT_X)} ${v(MotionEvent.AXIS_HAT_Y)}")
        return true
    }

    private fun onMouse(e: MotionEvent) {
        when (e.actionMasked) {
            MotionEvent.ACTION_MOVE -> send("m ${e.x} ${e.y}")
            MotionEvent.ACTION_SCROLL -> send("s ${e.getAxisValue(MotionEvent.AXIS_VSCROLL)}")
            MotionEvent.ACTION_BUTTON_PRESS -> send("b ${e.actionButton} 1")
            MotionEvent.ACTION_BUTTON_RELEASE -> send("b ${e.actionButton} 0")
        }
    }

    override fun onDestroy() {
        server?.close()
        sender.shutdown()
        super.onDestroy()
    }
}
