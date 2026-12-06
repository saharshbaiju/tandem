package io.github.saharshbaiju.tandem

import android.animation.ObjectAnimator
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ApplicationInfo
import android.content.res.ColorStateList
import android.graphics.Rect
import android.net.ConnectivityManager
import android.net.LinkAddress
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.SurfaceHolder
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.animation.LinearInterpolator
import android.view.animation.PathInterpolator
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import io.github.saharshbaiju.tandem.databinding.ActivityMainBinding
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.Executors

/**
 * Connect screen (Material 3) -> water-ripple transition -> full-bleed desktop.
 * At launch an ASCII splash ([AsciiSplashView]) ripples open onto it.
 *
 *  IDLE        connect card: scan the TUI's QR (or type an address), Connect.
 *  CONNECTING  ripples spread from where you tapped while we connect.
 *  LIVE        first frame decoded -> the connect screen dissolves like water
 *              into the video. No live indicator: chrome is just a slim
 *              edge handle that opens a side sheet (details + Disconnect).
 *  RECONNECTING  the link dropped after working; retries with backoff. A
 *              "Reconnecting…" pill says so (the picture is frozen meanwhile).
 *
 * Typing: the sheet's Keyboard button opens the phone's keyboard; what it
 * types goes to the computer (see [RemoteKeyboard]), with a key bar of Esc /
 * Tab / Ctrl / Alt / Super / arrows above it. While it is open the picture
 * shrinks into the space above the key bar, so the whole desktop stays in
 * view. A keyboard plugged into the phone types on the computer too.
 *
 * Touch or pointer: the sheet's switch picks how touches act. Touch (the
 * default) sends them as a touchscreen; Pointer makes the phone a mouse (see
 * [PointerGestures]), for apps that only drag with a mouse.
 *
 * Touch: while LIVE, and when the computer has touch input on, every touch
 * on the video goes to the computer (see [TouchForwarder]). Without touch, a
 * tap on the video just peeks the edge handle. On Android 10+ the middle of
 * each side edge is excluded from the back gesture then, so dragging a window
 * off the phone's edge isn't cancelled by the system.
 *
 * While streaming: a low-latency Wi-Fi lock is held, the display's fastest
 * refresh rate is requested (so a 120 Hz phone doesn't sit at 60), and
 * a network change (Wi-Fi back, cable plugged) retries a pending reconnect
 * at once instead of waiting out the backoff.
 *
 * Link upgrade: a stream that runs over Wi-Fi while the computer is also
 * reachable over a direct link (the USB cable plugged back in after a
 * reconnect fell back to Wi-Fi) moves to the direct link by itself; see
 * [checkDirectLink]. USB tethering never shows up as a network callback (the
 * phone is the router there), so this is checked every [DIRECT_CHECK_MS].
 *
 * Security: a computer is only ever connected to with its pairing key (and,
 * from a QR, its certificate fingerprint); see [SecureChannel]. A link from
 * outside the app (camera, browser, another app) only proposes a computer:
 * the user confirms it before it replaces the saved one.
 */
class MainActivity : AppCompatActivity(), SurfaceHolder.Callback, StreamSession.Listener {

    private lateinit var b: ActivityMainBinding
    private val ui = Handler(Looper.getMainLooper())
    private val prefs by lazy { getSharedPreferences("tandem", Context.MODE_PRIVATE) }

    private enum class State { IDLE, CONNECTING, LIVE, RECONNECTING }

    private var state = State.IDLE
    private var target: ConnectTarget? = null
    private var session: StreamSession? = null
    private var surfaceReady = false
    private var wantConnected = false
    private var everStreamed = false       // reconnect only after a stream worked
    private var reconnectAttempt = 0
    private var rippleStartedAt = 0L
    private var lastTouchX = -1f
    private var lastTouchY = -1f
    private var sheetOpen = false

    private var streamSize = ""
    private var serverConfig: ServerConfig? = null
    private var portrait = false           // the monitor is turned to portrait
    private var rotateAsked = false        // asked about this turn of the phone
    private val orientationWatcher by lazy {
        OrientationWatcher(this, ::displayDegrees) { turn -> onPhoneTurned(turn) }
    }
    private val dismissRotate = Runnable { hideRotatePrompt() }
    private var touchAllowed = false       // the computer accepted our pairing key
    private var touchRefusedReason = ""    // why not, shown in the side sheet
    private val touchForwarder = TouchForwarder { points -> session?.sendTouches(points) }
    private var keysAllowed = false        // the computer can type what we send
    private var pointerAllowed = false     // ...and offers pointer mode
    private val pointerMode get() = prefs.getBoolean(PREF_POINTER_MODE, false)
    private val pointerGestures by lazy {
        PointerGestures(slopPx = dp(8f), scrollStepPx = dp(40f)) { e -> session?.sendPointer(e) }
    }
    private var keyboardOpen = false       // the user asked for the phone keyboard
    private var imeShown = false           // ...and it is on screen
    private val remoteKeyboard = RemoteKeyboard(
        send = { keysym, pressed -> session?.sendKey(keysym, pressed) },
        onLatchChanged = { showLatches() },
    )
    private var linkHost = ""
    private var stopNote = ""              // why the last session dropped, for the sheet
    private var retryNotBefore = 0L        // uptimeMillis: the computer asked us to wait until then
    private var wifiLock: WifiManager.WifiLock? = null
    private val networks by lazy { NetworkWatcher(this) { lost -> ui.post { onNetworksChanged(lost) } } }
    private val prober = Executors.newSingleThreadExecutor { r -> Thread(r, "link-probe").apply { isDaemon = true } }
    private var probing = false
    private var directSwitchNotBefore = 0L  // uptimeMillis: a switch just failed, don't loop
    private var switchingToDirect = false   // the current session is being ended to move to USB
    private var switchedFrom = ""           // the Wi-Fi address that switch left
    private val directCheck = Runnable { checkDirectLink() }

    private val autoHide = Runnable { fadeChrome() }
    private val reconnect = Runnable { launchSession() }
    private val noVideoWatchdog = Runnable {
        if (state == State.CONNECTING && session != null) {
            failConnect("Connected to ${target?.title}, but no video arrived. " +
                "Check the terminal on your computer for errors.")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        b = ActivityMainBinding.inflate(layoutInflater)
        setContentView(b.root)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        b.surface.holder.addCallback(this)
        // Keep the picture clear of a punch-hole camera where the letterbox allows.
        ViewCompat.setOnApplyWindowInsetsListener(b.surface) { _, insets ->
            val cut = insets.getInsets(WindowInsetsCompat.Type.displayCutout())
            b.surface.setSafeInsets(cut.left, cut.top, cut.right, cut.bottom)
            insets
        }
        b.surface.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> updateGestureExclusion() }
        // A foldable unfolding or split screen changes it mid-stream.
        b.root.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> reportScreenSize() }
        networks.start()
        b.primaryBtn.setOnClickListener { onPrimary() }
        b.scanBtn.setOnClickListener { scan() }
        b.manualBtn.setOnClickListener { toggleManual() }
        b.editBtn.setOnClickListener { toggleManual(true) }
        b.codeInput.setOnEditorActionListener { _, id, _ ->
            if (id == EditorInfo.IME_ACTION_GO) { onPrimary(); true } else false
        }
        b.disconnectBtn.setOnClickListener { closeSheet(); userDisconnect("disconnect button") }
        setUpKeyboard()
        setUpRotation()
        b.edgeHandle.setOnClickListener { openSheet() }
        b.scrim.setOnClickListener { closeSheet() }
        b.surface.setOnClickListener {
            if (sheetOpen) closeSheet() else if (state != State.IDLE) peekChrome()
        }
        b.surface.setOnTouchListener { view, event -> forwardTouch(view, event) }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                // An edge swipe in immersive mode is easy to trigger by
                // accident (dragging a window near the phone's edge), so it
                // never drops a live stream: it opens the sheet, where
                // Disconnect is one deliberate tap away.
                when {
                    sheetOpen -> closeSheet()
                    keyboardOpen -> closeKeyboard()       // the key bar, keyboard minimised
                    state == State.LIVE || state == State.RECONNECTING -> openSheet()
                    state == State.CONNECTING -> userDisconnect("back while connecting")
                    else -> { isEnabled = false; onBackPressedDispatcher.onBackPressed() }
                }
            }
        })

        // park the side sheet off-screen until summoned
        b.controlSheet.visibility = View.INVISIBLE
        b.controlSheet.post {
            b.controlSheet.translationX = b.controlSheet.width + dp(24f)
            b.controlSheet.visibility = View.VISIBLE
        }

        target = ConnectTarget.load(prefs)
        handleIntent(intent)
        render()
        showSystemBars()
        // The website's splash, on a fresh launch (not after a re-theme).
        if (savedInstanceState == null) b.splash.run {}

        // Testing over adb: am start -n io.github.saharshbaiju.tandem.debug/.MainActivity
        //   --ez autoconnect true
        // Debug builds only, and never together with a link: otherwise any app
        // could make us connect to (and send touches to) a computer it chose.
        val debuggable = (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
        if (debuggable && intent?.data == null && target != null &&
            intent?.getBooleanExtra("autoconnect", false) == true) {
            b.root.post { startConnect(b.root.width * 0.7f, b.root.height * 0.6f) }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (state == State.IDLE) handleIntent(intent)
    }

    /**
     * tandem://… opened from the camera app, a browser or another app. Anything
     * on the phone can send such a link, so it never replaces the saved
     * computer silently: the user sees which computer it is and confirms.
     */
    private fun handleIntent(intent: Intent?) {
        val raw = intent?.dataString ?: return
        when (val parsed = ConnectTarget.parse(raw)) {
            is ConnectTarget.Companion.Parsed.Ok -> {
                val t = parsed.target
                if (t.sameComputerAs(target)) { setTarget(t); return }   // new addresses only
                MaterialAlertDialogBuilder(this)
                    .setTitle(getString(R.string.link_confirm_title, t.title))
                    .setMessage(getString(R.string.link_confirm_body, t.addressLine))
                    .setPositiveButton(R.string.link_confirm_yes) { _, _ -> setTarget(t) }
                    .setNegativeButton(android.R.string.cancel, null)
                    .show()
            }
            ConnectTarget.Companion.Parsed.Outdated -> showError(getString(R.string.qr_outdated))
            ConnectTarget.Companion.Parsed.Invalid -> {}
        }
    }

    // remember where the user touched, so the ripple starts under their finger
    override fun dispatchTouchEvent(ev: MotionEvent): Boolean {
        if (ev.actionMasked == MotionEvent.ACTION_DOWN) { lastTouchX = ev.x; lastTouchY = ev.y }
        return super.dispatchTouchEvent(ev)
    }

    /**
     * Live with touch allowed: the touch belongs to the desktop, so send it to
     * the computer and consume it. Otherwise return false so a tap falls
     * through to the click listener.
     */
    @SuppressLint("ClickableViewAccessibility")   // taps act on the remote desktop
    private fun forwardTouch(view: View, event: MotionEvent): Boolean {
        if (state != State.LIVE || sheetOpen) return false
        when {
            pointerMode && pointerAllowed -> pointerGestures.onTouch(view, event)
            touchAllowed -> touchForwarder.forward(view, event)
            else -> return false
        }
        return true
    }

    /** Touches reach the computer, one way or the other. */
    private fun inputLive() = touchAllowed || (pointerMode && pointerAllowed)

    private fun setPointerMode(on: Boolean) {
        if (on == pointerMode) return
        if (on && !pointerAllowed && state == State.LIVE) {
            Toast.makeText(this, R.string.pointer_off, Toast.LENGTH_LONG).show()
            b.inputModeGroup.check(R.id.touchModeBtn)
            return
        }
        pointerGestures.cancel()
        prefs.edit().putBoolean(PREF_POINTER_MODE, on).apply()
        fillSheet()
        updateGestureExclusion()
    }

    // ------------------------------------------------------------ connect card

    private fun onPrimary() {
        if (b.manualGroup.visibility == View.VISIBLE) {
            val t = ConnectTarget.manual(b.hostInput.text.toString(), b.portInput.text.toString(),
                b.codeInput.text.toString(), target)
            if (t == null) {
                showError(getString(R.string.manual_invalid))
                return
            }
            setTarget(t)
            hideKeyboard()
            b.manualGroup.visibility = View.GONE
        }
        val t = target
        if (t == null) { scan(); return }
        if (!t.isPaired) {
            // saved by a version before 0.5: no pairing code / certificate yet
            showError(getString(R.string.repair_needed))
            return
        }
        val (x, y) = if (lastTouchX >= 0) lastTouchX to lastTouchY else centerOf(b.primaryBtn)
        startConnect(x, y)
    }

    private fun scan() {
        hideError()
        val options = GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
            .enableAutoZoom()
            .build()
        GmsBarcodeScanning.getClient(this, options).startScan()
            .addOnSuccessListener { code ->
                when (val parsed = ConnectTarget.parse(code.rawValue)) {
                    is ConnectTarget.Companion.Parsed.Ok -> setTarget(parsed.target)
                    ConnectTarget.Companion.Parsed.Outdated -> showError(getString(R.string.qr_outdated))
                    ConnectTarget.Companion.Parsed.Invalid ->
                        showError("That QR code isn't from Tandem.")
                }
            }
            .addOnFailureListener {
                showError("The QR scanner isn't available on this phone " +
                    "(needs Google Play services). Enter the address manually.")
                toggleManual(true)
            }
    }

    private fun toggleManual(show: Boolean = b.manualGroup.visibility != View.VISIBLE) {
        b.manualGroup.visibility = if (show) View.VISIBLE else View.GONE
        if (show) {
            target?.let {
                b.hostInput.setText(it.hosts.first())
                b.portInput.setText(it.port.toString())
                if (it.isPaired) b.codeInput.setText(SecureChannel.displayKey(it.pairingKey))
            }
            b.hostInput.requestFocus()
        } else {
            hideKeyboard()
        }
        render()
    }

    private fun setTarget(newTarget: ConnectTarget) {
        // a fresh QR of the same computer keeps the address that last worked
        val t = newTarget.keepingLastGoodHostOf(target)
        target = t
        t.save(prefs)
        hideError()
        render()
    }

    /** Sync the connect card with [target] / manual mode. */
    private fun render() {
        val t = target
        val manual = b.manualGroup.visibility == View.VISIBLE
        b.targetRow.visibility = if (t != null && !manual) View.VISIBLE else View.GONE
        if (t != null) {
            b.targetName.text = t.title
            b.targetAddr.text = "${t.addressLine}  ·  port ${t.port}"
        }
        b.cardTitle.setText(if (t != null || manual) R.string.card_title_ready else R.string.card_title_new)
        b.cardBody.setText(if (t != null || manual) R.string.card_body_ready else R.string.card_body_new)
        val ready = t != null || manual
        b.primaryBtn.setText(if (ready) R.string.connect else R.string.scan_qr)
        b.primaryBtn.setIconResource(if (ready) R.drawable.ic_desktop else R.drawable.ic_qr_scan)
        b.scanBtn.visibility = if (ready) View.VISIBLE else View.GONE
        b.manualBtn.visibility = if (manual) View.GONE else View.VISIBLE
    }

    private fun showError(msg: String) {
        b.errorText.text = msg
        b.errorText.visibility = View.VISIBLE
    }

    private fun hideError() { b.errorText.visibility = View.GONE }

    // ---------------------------------------------------------------- sessions

    private fun startConnect(x: Float, y: Float) {
        if (target == null || state != State.IDLE) return
        hideError()
        wantConnected = true
        everStreamed = false
        reconnectAttempt = 0
        b.primaryBtn.isEnabled = false
        rippleStartedAt = SystemClock.uptimeMillis()
        b.connectScreen.startRipple(x, y)
        setState(State.CONNECTING)
        launchSession()
    }

    private fun launchSession() {
        val t = target ?: return
        if (!surfaceReady || !wantConnected || session != null) return
        setInputState(InputState())       // until the new session's INPT arrives
        acquireWifiLock()
        session = StreamSession(t, appVersion(), b.surface.holder.surface, this,
            networks::networkFor, networks::isDirect)
        reportScreenSize()
    }

    /**
     * The area the picture can fill (the whole window: it is drawn under the
     * system bars), for the computer to size its monitor to, and the
     * display's refresh rates, for it to pick a frame rate.
     */
    private fun reportScreenSize() {
        val session = session ?: return
        session.setScreenSize(b.root.width, b.root.height)
        // What the panel can show: the computer never streams faster
        // (linux/frame_rate.py). Sent with the size because they change
        // together: folding or unfolding a foldable moves the app to another
        // panel with its own refresh rates, and only the layout tells.
        // Unchanged rates are not sent again.
        session.setDisplayRates(modesAtCurrentSize().map { it.refreshRate })
    }

    private fun userDisconnect(why: String) {
        Log.i(TAG, "user disconnect: $why")
        wantConnected = false
        ui.removeCallbacks(reconnect)
        ui.removeCallbacks(noVideoWatchdog)
        session?.stop()          // its onStopped is ignored: session is nulled
        session = null
        releaseWifiLock()
        setState(State.IDLE)
        showConnectScreen()
    }

    /** First connection never produced video: settle the ripple, explain. */
    private fun failConnect(reason: String) {
        wantConnected = false
        ui.removeCallbacks(noVideoWatchdog)
        session?.stop()
        session = null
        releaseWifiLock()
        b.primaryBtn.isEnabled = true
        b.connectScreen.settle()
        setState(State.IDLE)
        showError(reason)
    }

    // Every callback checks it comes from the *current* session. A stale one
    // (stopped when the surface was recreated, say) must not touch state —
    // that race used to start a second decoder and loop connect/disconnect.

    override fun onConnected(session: StreamSession, host: String) = runOnUiThread {
        if (session !== this.session) return@runOnUiThread
        linkHost = host
        // Remember the address that worked: it's tried first next time, and
        // even after a newer QR of this computer lists other addresses.
        target?.takeIf { host.isNotEmpty() && it.lastGoodHost != host }?.let {
            target = it.copy(lastGoodHost = host).also { t -> t.save(prefs) }
        }
        if (state == State.CONNECTING) {
            ui.removeCallbacks(noVideoWatchdog)
            ui.postDelayed(noVideoWatchdog, 10_000)
        }
    }

    override fun onFirstFrame(session: StreamSession) = runOnUiThread {
        if (session !== this.session) return@runOnUiThread
        ui.removeCallbacks(noVideoWatchdog)
        everStreamed = true
        reconnectAttempt = 0
        stopNote = ""
        if (switchingToDirect) {
            switchingToDirect = false
            // The reconnect landed back on the same address, not the direct
            // link (it failed TLS, say): stay put a while instead of switching
            // back and forth.
            if (linkHost == switchedFrom) directSwitchNotBefore = SystemClock.uptimeMillis() + DIRECT_RETRY_MS
        }
        ui.removeCallbacks(directCheck)
        ui.postDelayed(directCheck, DIRECT_CHECK_MS)
        val wasConnecting = state == State.CONNECTING
        setState(State.LIVE)
        if (wasConnecting) {
            // let the drop ripple breathe a moment before the water opens up
            val wait = (MIN_RIPPLE_MS - (SystemClock.uptimeMillis() - rippleStartedAt))
                .coerceAtLeast(0)
            ui.postDelayed({
                if (state == State.LIVE) b.connectScreen.reveal { onRevealed() }
            }, wait)
        } else {
            showChrome()
        }
    }

    private fun onRevealed() {
        b.primaryBtn.isEnabled = true
        enterImmersive()
        showChrome()
    }

    override fun onStreamInfo(session: StreamSession, width: Int, height: Int) = runOnUiThread {
        if (session !== this.session) return@runOnUiThread
        streamSize = "$width × $height"
        // reshape the surface to the real stream aspect (letterbox, no stretch)
        b.surface.setAspectRatio(width, height)
        fillSheet()
    }

    override fun onServerConfig(session: StreamSession, config: ServerConfig) = runOnUiThread {
        if (session !== this.session) return@runOnUiThread
        serverConfig = config
        fillSheet()
        applyFrameRate()
    }

    override fun onInputState(session: StreamSession, state: InputState) =
        runOnUiThread {
            if (session !== this.session) return@runOnUiThread
            setInputState(state)
        }

    private fun setInputState(input: InputState) {
        touchAllowed = input.touch
        touchRefusedReason = input.reason
        keysAllowed = input.keys
        pointerAllowed = input.pointer
        // keys and buttons held when the link dropped are let go by the
        // computer itself
        if (!input.keys) { remoteKeyboard.releaseAll(); closeKeyboard() }
        if (!input.pointer) pointerGestures.cancel()
        fillSheet()
        updateGestureExclusion()
    }

    override fun onStopped(session: StreamSession, reason: String?, final: Boolean,
                           retryAfterMs: Long) = runOnUiThread {
        if (session !== this.session) return@runOnUiThread
        this.session = null
        setInputState(InputState())
        if (!wantConnected) return@runOnUiThread
        // Once this computer streamed to us it does speak TLS: a garbled
        // answer now is a broken link, not an outdated computer.
        val isFinal = final && !(everStreamed && reason == StreamSession.OUTDATED_COMPUTER)
        if (isFinal) {
            // Wrong pairing code, a different computer, an outdated version:
            // retrying can't fix it. Back to the connect screen, say why.
            failConnect(friendlyError(reason))
            if (everStreamed) showConnectScreen()
            return@runOnUiThread
        }
        if (!everStreamed) {
            failConnect(friendlyError(reason))
            return@runOnUiThread
        }
        // It worked before: keep the last frame up and retry with backoff
        // (cable re-plugged, Wi-Fi roam, daemon restarted for a config change).
        stopNote = if (switchingToDirect) "moving to the USB link" else reason.orEmpty()
        setState(State.RECONNECTING)
        // the computer may ask us to wait longer (e.g. all phone slots taken)
        val delay = maxOf(BACKOFF_MS[reconnectAttempt.coerceAtMost(BACKOFF_MS.size - 1)], retryAfterMs)
        retryNotBefore = SystemClock.uptimeMillis() + retryAfterMs
        reconnectAttempt++
        ui.removeCallbacks(reconnect)
        ui.postDelayed(reconnect, delay)
    }

    private fun friendlyError(reason: String?): String {
        val name = target?.title ?: "your computer"
        return when {
            reason == null -> "Couldn't connect to $name."
            reason == StreamSession.CERT_CHANGED || reason == StreamSession.OUTDATED_COMPUTER -> reason
            "pairing code" in reason || "paired with" in reason || "refused the connection" in reason ||
                "phones connected" in reason || "update the tandem app" in reason.lowercase() ->
                "$name: ${reason.replaceFirstChar(Char::uppercase)}."
            "refused" in reason.lowercase() ->
                "$name is reachable, but Tandem isn't running on it. " +
                    "Start it from the terminal (tandem → Start Tandem)."
            "couldn't reach" in reason || "timed out" in reason || "unreachable" in reason ->
                "Couldn't reach $name. Turn on USB tethering, or join the same Wi-Fi."
            else -> "Couldn't connect to $name: $reason"
        }
    }

    // ------------------------------------------------------------------ state

    private fun setState(s: State) {
        state = s
        if (s != State.LIVE) closeKeyboard()
        watchOrientation()
        if (s == State.IDLE && portrait) setPortrait(false)   // the connect screen is landscape
        render()
        fillSheet()
        updateGestureExclusion()
        applyFrameRate()
        if (s == State.RECONNECTING) showChrome()
        if (s == State.IDLE) {
            // no live chrome on the connect screen (a tap while connecting
            // could leave a stale "Connecting…" pill over the error)
            ui.removeCallbacks(autoHide)
            b.statusPill.animate().cancel()
            b.statusPill.visibility = View.GONE
            b.edgeHandle.visibility = View.GONE
        }
    }

    private fun showConnectScreen() {
        b.statusPill.visibility = View.GONE
        b.edgeHandle.visibility = View.GONE
        b.primaryBtn.isEnabled = true
        b.connectScreen.reset()
        b.connectScreen.alpha = 0f
        b.connectScreen.animate().alpha(1f).setDuration(250).start()
        showSystemBars()
    }

    // ------------------------------------------------------------- live chrome

    /**
     * Show the edge handle (the way to the side sheet) and, only while the
     * picture may be frozen, a "Connecting…" / "Reconnecting…" pill. A live
     * stream gets no indicator: the moving desktop says it already.
     */
    private fun showChrome() {
        val text = when (state) {
            State.RECONNECTING -> "Reconnecting…"
            State.CONNECTING -> "Connecting…"
            State.LIVE -> null
            State.IDLE -> return
        }
        if (text != null) {
            b.statusText.text = text
            b.dot.backgroundTintList = ColorStateList.valueOf(getColor(R.color.pending))
            appear(b.statusPill)
        } else if (b.statusPill.visibility == View.VISIBLE) {
            b.statusPill.animate().alpha(0f).translationY(-dp(12f)).setDuration(250)
                .withEndAction { b.statusPill.visibility = View.GONE }.start()
        }
        appear(b.edgeHandle, 0.9f)
        ui.removeCallbacks(autoHide)
        if (state == State.LIVE && !sheetOpen) ui.postDelayed(autoHide, 2800)
    }

    private fun peekChrome() = showChrome()

    private fun appear(v: View, target: Float = 1f) {
        if (v.visibility != View.VISIBLE) {
            v.visibility = View.VISIBLE
            v.alpha = 0f
            v.translationY = if (v === b.statusPill) -dp(12f) else 0f
        }
        v.animate().alpha(target).translationY(0f).setDuration(220)
            .setInterpolator(EMPHASIZED).start()
    }

    /** Fade any pill out and dim the handle so the desktop is unobstructed. */
    private fun fadeChrome() {
        b.statusPill.animate().alpha(0f).translationY(-dp(12f)).setDuration(400)
            .withEndAction { b.statusPill.visibility = View.GONE }.start()
        b.edgeHandle.animate().alpha(0.25f).setDuration(400).start()
    }

    // -------------------------------------------------------------- side sheet

    private fun openSheet() {
        if (sheetOpen) return
        sheetOpen = true
        ui.removeCallbacks(autoHide)
        fillSheet()
        b.scrim.alpha = 0f
        b.scrim.visibility = View.VISIBLE
        b.scrim.animate().alpha(1f).setDuration(220).start()
        b.controlSheet.animate().translationX(0f).setDuration(380)
            .setInterpolator(EMPHASIZED).start()
        b.edgeHandle.animate().alpha(0f).setDuration(150).start()
        updateGestureExclusion()
    }

    private fun closeSheet() {
        if (!sheetOpen) return
        sheetOpen = false
        b.scrim.animate().alpha(0f).setDuration(200)
            .withEndAction { b.scrim.visibility = View.GONE }.start()
        b.controlSheet.animate().translationX(b.controlSheet.width + dp(24f))
            .setDuration(300).setInterpolator(EMPHASIZED).start()
        if (state != State.IDLE) showChrome()
        updateGestureExclusion()
    }

    private fun fillSheet() {
        val sc = serverConfig
        b.sheetTitle.text = sc?.host?.ifBlank { null } ?: target?.title ?: "—"
        val link = when {
            linkHost.startsWith("192.168.42.") -> "USB tethering"
            linkHost == "127.0.0.1" -> "USB (adb)"
            linkHost.isNotEmpty() -> "Wi-Fi"
            else -> ""
        }
        b.sheetSubtitle.text = when (state) {
            State.LIVE -> "Connected via $link  ·  $linkHost"
            State.RECONNECTING -> if (stopNote.isEmpty()) "Reconnecting…" else "Reconnecting… ($stopNote)"
            State.CONNECTING -> "Connecting…"
            State.IDLE -> "Not connected"
        }
        b.sheetRes.text = streamSize.ifEmpty { sc?.takeIf { it.width > 0 }?.let { "${it.width} × ${it.height}" } ?: "—" }
        b.sheetFps.text = sc?.takeIf { it.fps > 0 }?.let { fpsText(it) } ?: "—"
        b.sheetScale.text = sc?.takeIf { it.scale > 0 }?.let { fmtScale(it.scale) } ?: "—"
        b.sheetSide.text = sc?.side?.takeIf { it.isNotEmpty() }
            ?.let { "${it.replaceFirstChar(Char::uppercase)} of main" } ?: "—"
        b.sheetQuality.text = sc?.takeIf { it.quality.isNotEmpty() }?.let {
            it.quality.replaceFirstChar(Char::uppercase) +
                if (it.bitrate.isNotEmpty()) " · ${it.bitrate}bps" else ""
        } ?: "—"
        b.sheetTouch.text = when {
            pointerMode && pointerAllowed -> getString(R.string.touch_pointer)
            touchAllowed -> getString(R.string.touch_on)
            state == State.LIVE && session != null -> getString(R.string.touch_off)
            else -> "—"
        }
        val touchNote = when {
            pointerMode && pointerAllowed -> getString(R.string.pointer_hint)
            touchAllowed -> getString(R.string.touch_on_hint)
            else -> touchRefusedReason
        }
        b.sheetTouchNote.text = touchNote
        b.sheetTouchNote.visibility = if (touchNote.isEmpty() || state == State.IDLE) View.GONE else View.VISIBLE
        b.keyboardBtn.alpha = if (keysAllowed) 1f else 0.5f
        b.sheetBackend.text = when (sc?.backend) {
            "hyprland" -> "Hyprland"
            "gnome" -> "GNOME"
            "kde" -> "KDE Plasma"
            null, "" -> "—"
            else -> sc.backend
        }
    }

    /** 1.0 -> "1×", 1.25 -> "1.25×". */
    private fun fmtScale(scale: Double): String {
        val s = if (scale == scale.toLong().toDouble()) scale.toLong().toString() else scale.toString()
        return "$s×"
    }

    // ------------------------------------------------------------- rotation

    /**
     * Portrait: while streaming, the phone can turn the computer's monitor
     * to portrait (and back). The screen stays locked to the orientation
     * picked, so a phone turned in the hand only asks, for a few seconds,
     * whether the monitor should turn too (OrientationWatcher); the rotate
     * button in the sheet turns it any time. Turning sends the new screen
     * size (SIZE), and the computer resizes its monitor to it when "fit to
     * device" is on (linux/device_fit.py). Back on the connect screen the
     * app is landscape again.
     */
    private fun setUpRotation() {
        b.rotateBtn.setOnClickListener { closeSheet(); setPortrait(!portrait) }
        b.rotatePromptBtn.setOnClickListener { hideRotatePrompt(); setPortrait(!portrait) }
        // The prompt is laid out for one screen shape (showRotatePrompt). If the
        // screen turns while it is up, it would be left half off screen; the
        // question is answered by then anyway, so it just goes.
        b.root.addOnLayoutChangeListener { _, l, t, r, btm, oldL, oldT, oldR, oldB ->
            if (r - l != oldR - oldL || btm - t != oldB - oldT) hideRotatePrompt()
        }
    }

    private fun setPortrait(on: Boolean) {
        if (on && serverConfig?.fitsDevice == false) {
            Toast.makeText(this, R.string.rotate_needs_fit, Toast.LENGTH_LONG).show()
            return
        }
        portrait = on
        rotateAsked = false
        // Tell the computer the turned size straight away, before the screen
        // has even turned, so the monitor resizes without waiting. The layout
        // that follows reports the same size (no second resize), or the real
        // one if it differs.
        val (w, h) = b.root.width to b.root.height
        if (w > 0 && h > 0 && (w > h) == on) session?.setScreenSize(h, w, now = true)
        requestedOrientation = if (on) ActivityInfo.SCREEN_ORIENTATION_USER_PORTRAIT
                               else ActivityInfo.SCREEN_ORIENTATION_USER_LANDSCAPE
        orientationWatcher.reset()
        b.rotateBtn.contentDescription =
            getString(if (on) R.string.rotate_to_landscape else R.string.rotate_to_portrait)
    }

    /** Watch the phone being turned while streaming (and the app is in front). */
    private fun watchOrientation() {
        if (state == State.LIVE && hasWindowFocus() && orientationWatcher.canDetectOrientation()) {
            orientationWatcher.enable()
        } else {
            orientationWatcher.disable()
            hideRotatePrompt()
        }
    }

    private fun onPhoneTurned(turn: Int) {
        if (turn == 90 || turn == 270) {
            if (!rotateAsked) showRotatePrompt()
        } else {
            rotateAsked = false         // back as drawn: the next turn asks again
            hideRotatePrompt()
        }
    }

    private fun showRotatePrompt() {
        val turn = orientationWatcher.turn
        if (state != State.LIVE || sheetOpen || (turn != 90 && turn != 270)) return
        // Rotation lock on: the user wants the phone to stay as it is.
        if (Settings.System.getInt(contentResolver, Settings.System.ACCELEROMETER_ROTATION, 0) == 0) return
        if (serverConfig?.fitsDevice == false) return
        // Just after a turn was asked for, Android rotates the screen a
        // moment later. Until then the phone still looks turned against the
        // old screen; a prompt now would be laid out for the old size and
        // asking the opposite question. Once the screen matches, the turn
        // reads 0 again.
        val (w, h) = b.root.width to b.root.height
        if (w == 0 || h == 0 || (h > w) != portrait) return
        rotateAsked = true
        b.rotatePromptText.setText(if (portrait) R.string.rotate_prompt_landscape
                                   else R.string.rotate_prompt_portrait)
        b.rotatePromptFrame.turn = turn
        // The card's width runs along the screen's long side, as the phone
        // is held now (turned sideways against the screen).
        val across = maxOf(w, h)
        val lp = b.rotatePrompt.layoutParams
        val width = minOf(dp(300f).toInt(), across - dp(32f).toInt())
        if (lp.width != width) { lp.width = width; b.rotatePrompt.layoutParams = lp }
        b.rotatePromptFrame.visibility = View.VISIBLE
        ObjectAnimator.ofInt(b.rotatePromptTimer, "progress", 1000, 0).apply {
            duration = ROTATE_PROMPT_MS
            interpolator = LinearInterpolator()
            start()
        }
        ui.removeCallbacks(dismissRotate)
        ui.postDelayed(dismissRotate, ROTATE_PROMPT_MS)
    }

    private fun hideRotatePrompt() {
        ui.removeCallbacks(dismissRotate)
        b.rotatePromptFrame.visibility = View.GONE
    }

    /** The display's rotation in degrees (0, 90, 180, 270). */
    private fun displayDegrees(): Int {
        val rotation = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display?.rotation ?: 0
                       else @Suppress("DEPRECATION") windowManager.defaultDisplay.rotation
        return rotation * 90
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        watchOrientation()
    }

    // ------------------------------------------------------------- keyboard

    private fun setUpKeyboard() {
        b.keyboardTarget.keyboard = remoteKeyboard
        b.inputModeGroup.check(if (pointerMode) R.id.pointerModeBtn else R.id.touchModeBtn)
        b.inputModeGroup.addOnButtonCheckedListener { _, id, checked ->
            if (checked) setPointerMode(id == R.id.pointerModeBtn)
        }
        b.keyboardBtn.setOnClickListener { openKeyboard() }
        b.keyboardToggleBtn.setOnClickListener { if (imeShown) hidePhoneKeyboard() else showPhoneKeyboard() }
        b.keyboardCloseBtn.setOnClickListener { closeKeyboard() }
        val taps = mapOf(
            b.keyEsc to Keysyms.ESCAPE, b.keyTab to Keysyms.TAB, b.keyDel to Keysyms.DELETE,
            b.keyLeft to Keysyms.LEFT, b.keyRight to Keysyms.RIGHT,
            b.keyUp to Keysyms.UP, b.keyDown to Keysyms.DOWN,
        )
        for ((button, keysym) in taps) button.setOnClickListener { remoteKeyboard.tap(keysym) }
        for ((button, keysym) in latchKeys()) {
            button.setOnClickListener { remoteKeyboard.toggleLatch(keysym) }
        }
        showLatches()
        for (button in taps.keys) {
            button.backgroundTintList = ColorStateList.valueOf(getColor(R.color.surface_4))
            button.setTextColor(getColor(R.color.ink))
        }
        // Follow the phone's keyboard: a docked one has a height, so the key
        // bar sits on it and the picture fits above; a floating one (Gboard's
        // floating mode) has none, so the bar stays at the bottom and the
        // picture keeps nearly the whole screen. Its visibility, not its
        // height, says whether it is up. It going away by itself (Back, its
        // own hide key) leaves the key bar, like the minimise button.
        ViewCompat.setOnApplyWindowInsetsListener(b.root) { _, insets ->
            if (keyboardOpen) {
                imeShown = insets.isVisible(WindowInsetsCompat.Type.ime())
                layOutForKeyboard(insets.getInsets(WindowInsetsCompat.Type.ime()).bottom)
                showImeToggle()
            }
            insets
        }
    }

    private fun latchKeys() = listOf(
        b.keyCtrl to Keysyms.CONTROL_L, b.keyAlt to Keysyms.ALT_L, b.keySuper to Keysyms.SUPER_L,
    )

    private fun openKeyboard() {
        if (!keysAllowed) {
            Toast.makeText(this, R.string.keyboard_off, Toast.LENGTH_LONG).show()
            return
        }
        closeSheet()
        keyboardOpen = true
        imeShown = false
        layOutForKeyboard(0)
        showPhoneKeyboard()
    }

    private fun showPhoneKeyboard() {
        b.keyboardTarget.requestFocus()
        WindowInsetsControllerCompat(window, b.keyboardTarget).show(WindowInsetsCompat.Type.ime())
    }

    /** Minimise: the phone's keyboard goes, the key bar stays. */
    private fun hidePhoneKeyboard() {
        WindowInsetsControllerCompat(window, b.keyboardTarget).hide(WindowInsetsCompat.Type.ime())
        if (state == State.LIVE) enterImmersive()
    }

    /** The bar's minimise / restore button shows what a tap will do. */
    private fun showImeToggle() {
        b.keyboardToggleBtn.setIconResource(if (imeShown) R.drawable.ic_keyboard_hide else R.drawable.ic_keyboard)
        b.keyboardToggleBtn.contentDescription =
            getString(if (imeShown) R.string.keyboard_hide else R.string.keyboard_show)
    }

    /** Close the keyboard and put the picture back. Safe to call any time. */
    private fun closeKeyboard() {
        val wasOpen = keyboardOpen
        keyboardOpen = false
        imeShown = false
        remoteKeyboard.releaseAll()
        b.keyBar.visibility = View.GONE
        setSurfaceBottom(0)
        if (wasOpen) {
            WindowInsetsControllerCompat(window, b.keyboardTarget).hide(WindowInsetsCompat.Type.ime())
            b.keyboardTarget.clearFocus()
            if (state == State.LIVE) enterImmersive()
        }
    }

    private fun layOutForKeyboard(imeHeight: Int) {
        b.keyBar.visibility = View.VISIBLE
        b.keyBar.translationY = -imeHeight.toFloat()
        if (b.keyBar.height > 0) {
            setSurfaceBottom(imeHeight + b.keyBar.height)
        } else {
            // first time shown: its height is known after this layout pass
            setSurfaceBottom(imeHeight + dp(52f).toInt())
            b.keyBar.post { if (keyboardOpen && b.keyBar.height > 0) layOutForKeyboard(imeHeight) }
        }
    }

    /** Keep the picture above [px] pixels at the bottom (it letterboxes to fit). */
    private fun setSurfaceBottom(px: Int) {
        val lp = b.surface.layoutParams as ViewGroup.MarginLayoutParams
        if (lp.bottomMargin == px) return
        lp.bottomMargin = px
        b.surface.layoutParams = lp
    }

    /** Latched Ctrl / Alt / Super stand out until the next key uses them. */
    private fun showLatches() {
        for ((button, keysym) in latchKeys()) {
            val on = keysym in remoteKeyboard.latched
            button.backgroundTintList = ColorStateList.valueOf(
                getColor(if (on) R.color.ink else R.color.surface_4))
            button.setTextColor(getColor(if (on) R.color.black else R.color.ink))
        }
    }

    /**
     * A keyboard plugged into the phone types on the computer while live
     * (Back, volume and the like stay the phone's).
     */
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (state == State.LIVE && keysAllowed && !sheetOpen && remoteKeyboard.onKeyEvent(event)) {
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    // ------------------------------------------------------------------ misc

    /**
     * Each time the app comes to the front, asks GitHub whether a newer
     * Tandem is out (see [UpdateCheck]), and shows the card on the connect
     * screen: an update, or else a beta the user may want to try. The button
     * opens the release page; Later / No thanks hides it until a newer
     * version. No internet yet: the last answer is shown, and the check runs
     * as soon as a connection with internet comes up while the app is open.
     *
     * Only in the GitHub build (BuildConfig.UPDATE_CHECK): the Play build is
     * updated by Play, and must not send users elsewhere for updates.
     */
    override fun onStart() {
        super.onStart()
        checkForUpdate()
    }

    override fun onStop() {
        stopWaitingForInternet()
        super.onStop()
    }

    private val updateCheckRunning = AtomicBoolean(false)
    private var internetWaiter: ConnectivityManager.NetworkCallback? = null

    private fun checkForUpdate() {
        if (!BuildConfig.UPDATE_CHECK) return
        val online = hasInternet()
        if (!online) waitForInternet()
        if (!updateCheckRunning.compareAndSet(false, true)) return
        val current = appVersion()
        // Its own thread: a slow network must not hold up the link probes.
        Thread({
            val release = try {
                UpdateCheck.check(prefs, current, online)
            } finally {
                updateCheckRunning.set(false)
            }
            ui.post { if (!isFinishing && !isDestroyed) showUpdate(release, current) }
        }, "update-check").apply { isDaemon = true }.start()
    }

    /** A network with working internet (not just a USB link to the computer). */
    private fun hasInternet(): Boolean {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return false
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
    }

    /** Check once internet comes up (until the app goes to the background). */
    private fun waitForInternet() {
        if (internetWaiter != null) return
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        val waiter = object : ConnectivityManager.NetworkCallback() {
            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)) {
                    ui.post {
                        if (internetWaiter !== this) return@post
                        stopWaitingForInternet()
                        checkForUpdate()
                    }
                }
            }
        }
        val request = NetworkRequest.Builder()
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            .build()
        try {
            cm.registerNetworkCallback(request, waiter)
            internetWaiter = waiter
        } catch (e: RuntimeException) {     // too many callbacks: the next start checks
            Log.w(TAG, "can't wait for internet", e)
        }
    }

    private fun stopWaitingForInternet() {
        val waiter = internetWaiter ?: return
        internetWaiter = null
        try {
            getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(waiter)
        } catch (_: IllegalArgumentException) {}
    }

    /** Show the update / beta card for [release], or hide it (up to date). */
    private fun showUpdate(release: UpdateCheck.Release?, current: String) {
        if (release == null) {
            b.updateCard.visibility = View.GONE
            return
        }
        if (release.beta) {
            b.updateTitle.setText(R.string.beta_title)
            b.updateBody.text = getString(R.string.beta_body, release.version)
            b.updateLaterBtn.setText(R.string.beta_later)
            b.updateBtn.setText(R.string.beta_action)
        } else {
            b.updateTitle.setText(R.string.update_title)
            b.updateBody.text = getString(R.string.update_body, release.version,
                                          current.removeSuffix("-debug"))
            b.updateLaterBtn.setText(R.string.update_later)
            b.updateBtn.setText(R.string.update_action)
        }
        b.updateBtn.setOnClickListener {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(release.pageUrl)))
            } catch (_: ActivityNotFoundException) {
                Toast.makeText(this, R.string.update_no_browser, Toast.LENGTH_LONG).show()
            }
        }
        b.updateLaterBtn.setOnClickListener {
            UpdateCheck.dismiss(prefs, release)
            b.updateCard.visibility = View.GONE
        }
        b.updateCard.visibility = View.VISIBLE
    }

    private fun dp(v: Float) = v * resources.displayMetrics.density

    private fun appVersion(): String = try {
        packageManager.getPackageInfo(packageName, 0).versionName ?: ""
    } catch (_: Exception) {
        ""
    }

    private fun centerOf(v: View): Pair<Float, Float> {
        val loc = IntArray(2); v.getLocationInWindow(loc)
        val root = IntArray(2); b.root.getLocationInWindow(root)
        return (loc[0] - root[0] + v.width / 2f) to (loc[1] - root[1] + v.height / 2f)
    }

    private fun hideKeyboard() {
        val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
        imm.hideSoftInputFromWindow(b.root.windowToken, 0)
    }

    private fun enterImmersive() {
        WindowInsetsControllerCompat(window, window.decorView).apply {
            hide(WindowInsetsCompat.Type.systemBars())
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
    }

    private fun showSystemBars() {
        WindowInsetsControllerCompat(window, window.decorView).apply {
            show(WindowInsetsCompat.Type.systemBars())
            // always light icons: the app is always black
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
    }

    // ------------------------------------------------------- streaming extras

    /**
     * Android 10+: while touches go to the desktop, take the middle of each
     * side edge away from the back gesture (the system allows ~200 dp per
     * edge), so a drag that reaches the edge isn't cancelled mid-way. The
     * rest of the edge still opens the sheet.
     */
    private fun updateGestureExclusion() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return
        val v = b.surface
        val exclude = state == State.LIVE && inputLive() && !sheetOpen && v.width > 0 && v.height > 0
        v.systemGestureExclusionRects = if (!exclude) emptyList() else {
            val edge = dp(EDGE_EXCLUSION_WIDTH_DP).toInt()
            val tall = minOf(v.height, dp(EDGE_EXCLUSION_HEIGHT_DP).toInt())
            val top = (v.height - tall) / 2
            listOf(Rect(0, top, edge, top + tall), Rect(v.width - edge, top, v.width, top + tall))
        }
    }

    /**
     * The sheet's frame rate: "60 Hz", or "45 Hz (max 60, display)" when this
     * phone or another one watching made the computer stream below the rate
     * set there (linux/frame_rate.py).
     */
    private fun fpsText(sc: ServerConfig): String {
        if (sc.fpsMax <= sc.fps) return "${sc.fps} Hz"
        val why = when (sc.fpsReason) {
            "display" -> ", display"
            "decoder", "decoder lag" -> ", decoder"
            else -> ""
        }
        return "${sc.fps} Hz (max ${sc.fpsMax}$why)"
    }

    /**
     * While streaming, ask for the display's fastest refresh rate at the
     * current resolution, preferring one that is a whole multiple of the
     * stream's fps (a 60 fps stream on a 144/120 Hz panel gets 120 Hz: no
     * judder). OEM video heuristics often hold a full-screen SurfaceView at
     * 60 Hz, which adds vsync wait to every frame and slows touch sampling.
     * Cleared when idle so the phone's own policy applies again.
     *
     * Deliberately not Surface.setFrameRate(fps, FIXED_SOURCE): that tells
     * the system the content *is* fps, and it then happily drops a 120 Hz
     * panel to 60 Hz for a 60 fps stream, doubling the scan-out wait.
     * preferredDisplayModeId works the same on every API level we support.
     */
    private fun applyFrameRate() {
        val streaming = state == State.LIVE || state == State.RECONNECTING
        val mode = if (streaming) displayModeFor(serverConfig?.fps ?: 0) else 0
        val attrs = window.attributes
        if (attrs.preferredDisplayModeId != mode) {
            attrs.preferredDisplayModeId = mode
            window.attributes = attrs
        }
    }

    /**
     * The display mode at the current resolution with the highest refresh
     * rate that is a whole multiple of [fps], else the highest one
     * (also when [fps] is 0 = unknown). 0 = no preference.
     */
    private fun displayModeFor(fps: Int): Int {
        val sameSize = modesAtCurrentSize()
        val rate = FrameRates.bestRefresh(sameSize.map { it.refreshRate }, fps) ?: return 0
        return sameSize.firstOrNull { it.refreshRate == rate }?.modeId ?: 0
    }

    /** The display's modes at its current resolution (only the refresh rate differs). */
    private fun modesAtCurrentSize(): List<android.view.Display.Mode> {
        val screen = (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) this.display
                      else @Suppress("DEPRECATION") windowManager.defaultDisplay) ?: return emptyList()
        val current = screen.mode
        return screen.supportedModes.filter {
            it.physicalWidth == current.physicalWidth && it.physicalHeight == current.physicalHeight
        }
    }

    /**
     * While LIVE over Wi-Fi: if one of the computer's addresses is now on a
     * direct link (USB tethering, adb) and Tandem answers there, end this
     * session; the reconnect prefers the direct link (StreamSession.connectAny).
     * The probe is a bare TCP connect that is closed at once, which the daemon
     * treats as a lost connect race: not logged, not counted as a failed
     * pairing. Runs every [DIRECT_CHECK_MS] and stops once on a direct link.
     */
    private fun checkDirectLink() {
        ui.removeCallbacks(directCheck)
        val t = target
        val current = session
        if (state != State.LIVE || t == null || current == null || !wantConnected) return
        ui.postDelayed(directCheck, DIRECT_CHECK_MS)
        if (probing || SystemClock.uptimeMillis() < directSwitchNotBefore) return
        val onHost = linkHost
        probing = true
        prober.execute {
            val found = try {
                if (networks.isDirect(onHost)) null
                else t.candidateHosts.firstOrNull { it != onHost && networks.isDirect(it) && reachable(it, t.port) }
            } catch (_: Exception) { null }
            ui.post {
                probing = false
                if (found != null && session === current && state == State.LIVE && linkHost == onHost) {
                    Log.i(TAG, "$found is reachable over a direct link; moving off $onHost")
                    switchingToDirect = true
                    switchedFrom = onHost
                    reconnectAttempt = 0
                    current.stop()   // onStopped reconnects; connectAny prefers the direct link
                }
            }
        }
    }

    private fun reachable(host: String, port: Int): Boolean = try {
        Socket().use { it.connect(InetSocketAddress(InetAddress.getByName(host), port), PROBE_TIMEOUT_MS) }
        true
    } catch (_: Exception) { false }

    /**
     * A network came or went. A pending reconnect retries at once (Wi-Fi
     * back, cable plugged in). If the network carrying a live stream went
     * away, end that session now rather than after the read timeout.
     */
    private fun onNetworksChanged(lost: LinkProperties?) {
        if (!wantConnected) return
        if (lost != null && state == State.LIVE && NetworkWatcher.holds(lost, linkHost)) {
            Log.i(TAG, "the network carrying the stream went away")
            session?.stop()
            return
        }
        if (state == State.RECONNECTING && session == null) {
            ui.removeCallbacks(reconnect)
            reconnectAttempt = 0
            // ...but still no sooner than the computer asked (all slots taken)
            val wait = maxOf(NETWORK_SETTLE_MS, retryNotBefore - SystemClock.uptimeMillis())
            ui.postDelayed(reconnect, wait)
        }
    }

    @SuppressLint("WifiManagerLeak")
    private fun acquireWifiLock() {
        if (wifiLock?.isHeld == true) return
        val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        @Suppress("DEPRECATION")
        val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q)
            WifiManager.WIFI_MODE_FULL_LOW_LATENCY else WifiManager.WIFI_MODE_FULL_HIGH_PERF
        wifiLock = wm.createWifiLock(mode, "tandem:stream").apply {
            setReferenceCounted(false)
            try { acquire() } catch (_: Exception) {}
        }
    }

    private fun releaseWifiLock() {
        try { wifiLock?.takeIf { it.isHeld }?.release() } catch (_: Exception) {}
    }

    // --- SurfaceHolder.Callback ---

    override fun surfaceCreated(holder: SurfaceHolder) {
        surfaceReady = true
        applyFrameRate()
        if (wantConnected) launchSession()
    }

    override fun surfaceChanged(holder: SurfaceHolder, f: Int, w: Int, h: Int) {}

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        surfaceReady = false
        // The decoder must let go of the Surface before this returns. Null the
        // field first so the session's own onStopped is recognised as stale.
        val s = session
        session = null
        s?.stopAndJoin()
        // in the background: no stream, so no reason to keep Wi-Fi awake
        releaseWifiLock()
        if (wantConnected && everStreamed) setState(State.RECONNECTING)
    }

    override fun onDestroy() {
        super.onDestroy()
        wantConnected = false
        ui.removeCallbacksAndMessages(null)
        session?.stop()
        releaseWifiLock()
        networks.stop()
        prober.shutdownNow()
    }

    companion object {
        private const val TAG = "MainActivity"
        private const val MIN_RIPPLE_MS = 550L
        private val BACKOFF_MS = longArrayOf(300, 800, 1500, 2500, 3000)
        private const val NETWORK_SETTLE_MS = 300L     // let routes / DHCP settle first
        private const val DIRECT_CHECK_MS = 2000L      // how often a Wi-Fi stream looks for USB
        private const val DIRECT_RETRY_MS = 30_000L    // after a switch that didn't stick
        private const val PROBE_TIMEOUT_MS = 500
        private const val PREF_POINTER_MODE = "input.pointer_mode"
        private const val ROTATE_PROMPT_MS = 5000L     // the question goes away after this
        private const val EDGE_EXCLUSION_WIDTH_DP = 32f
        private const val EDGE_EXCLUSION_HEIGHT_DP = 200f
        private val EMPHASIZED = PathInterpolator(0.2f, 0f, 0f, 1f)
    }
}

/**
 * Tracks the phone's networks and their addresses, including ones without
 * internet (a PC hotspot, a travel router, Ethernet): VPNs are left out.
 * [networkFor] tells [StreamSession] which network holds a computer's
 * address on its subnet so the socket can be bound to it; [onChange] fires
 * (on a system thread) when networks come or go, with the lost network's
 * properties when one went away.
 */
private class NetworkWatcher(
    context: Context,
    private val onChange: (lost: LinkProperties?) -> Unit,
) : ConnectivityManager.NetworkCallback() {

    private val cm = context.getSystemService(ConnectivityManager::class.java)
    private val links = ConcurrentHashMap<Network, LinkProperties>()

    fun start() {
        val request = NetworkRequest.Builder()
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()
        try { cm?.registerNetworkCallback(request, this) } catch (e: Exception) {
            Log.w("NetworkWatcher", "can't watch networks", e)   // reconnects still back off
        }
    }

    fun stop() {
        try { cm?.unregisterNetworkCallback(this) } catch (_: Exception) {}
        links.clear()
    }

    fun networkFor(address: InetAddress): Network? =
        links.entries.firstOrNull { (_, lp) -> lp.linkAddresses.any { onSubnet(it, address) } }?.key

    /**
     * True if [host] (an IP literal) is reached over a link the phone provides
     * itself: USB tethering (or the phone's own hotspot), or 127.0.0.1 through
     * adb. Such a link is the phone's *downstream* interface, which Android
     * never reports as a [Network]. So: an interface that is up, has [host]
     * on its subnet, and is not the interface of any network the system knows.
     * Works for any tether subnet and interface name (rndis0, usb0, ncm0...).
     * Does blocking interface enumeration: call it off the UI thread.
     */
    fun isDirect(host: String): Boolean {
        val address = literal(host) ?: return false
        if (address.isLoopbackAddress) return true
        val known = HashSet<String>()
        try {
            @Suppress("DEPRECATION")
            cm?.allNetworks?.forEach { n -> cm.getLinkProperties(n)?.interfaceName?.let(known::add) }
        } catch (_: Exception) {}
        links.values.mapNotNullTo(known) { it.interfaceName }
        val interfaces = try { NetworkInterface.getNetworkInterfaces()?.toList() } catch (_: Exception) { null }
            ?: return false
        return interfaces.any { nif ->
            try {
                nif.isUp && !nif.isLoopback && nif.name !in known &&
                    nif.interfaceAddresses.any { ia ->
                        val a = ia.address
                        a != null && (a is Inet4Address) == (address is Inet4Address) &&
                            onSubnet(a.address, ia.networkPrefixLength.toInt(), address)
                    }
            } catch (_: Exception) { false }
        }
    }

    override fun onLinkPropertiesChanged(network: Network, lp: LinkProperties) {
        val before = links.put(network, lp)
        if (before?.linkAddresses != lp.linkAddresses) onChange(null)
    }

    override fun onLost(network: Network) {
        onChange(links.remove(network))
    }

    companion object {
        /** [host] (an IP literal) is on one of [lp]'s subnets. */
        fun holds(lp: LinkProperties, host: String): Boolean {
            val address = literal(host) ?: return false
            return lp.linkAddresses.any { onSubnet(it, address) }
        }

        /** [host] as an address if it is an IP literal: never a DNS lookup. */
        private fun literal(host: String): InetAddress? {
            val isLiteral = host.isNotEmpty() && (host.all { it.isDigit() || it == '.' } || ':' in host)
            if (!isLiteral) return null
            return try { InetAddress.getByName(host) } catch (_: Exception) { null }
        }

        private fun onSubnet(link: LinkAddress, address: InetAddress): Boolean =
            onSubnet(link.address.address, link.prefixLength, address)

        private fun onSubnet(a: ByteArray, prefixLength: Int, address: InetAddress): Boolean {
            val b = address.address
            if (a.size != b.size || address.isLoopbackAddress) return false
            val bits = prefixLength.coerceIn(0, a.size * 8)
            for (i in 0 until bits / 8) if (a[i] != b[i]) return false
            val rest = bits % 8
            if (rest == 0) return true
            val mask = (0xFF shl (8 - rest)) and 0xFF
            return (a[bits / 8].toInt() and mask) == (b[bits / 8].toInt() and mask)
        }
    }
}
