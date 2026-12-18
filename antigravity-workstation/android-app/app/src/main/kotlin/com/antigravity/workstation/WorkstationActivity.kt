package com.antigravity.workstation

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.InputDevice
import android.view.KeyCharacterMap
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import kotlin.math.abs

data class StationEntry(
    val id: String,
    var name: String,
    val kind: String, // "terminal", "desktop", "lab", "portal"
    var url: String
)

class WorkstationActivity : Activity() {

    private val bgColor = Color.parseColor("#090B10")
    private val barColor = Color.parseColor("#121622")
    private val cardColor = Color.parseColor("#1B2133")
    private val borderColor = Color.parseColor("#2A3348")
    private val textColor = Color.parseColor("#EDF2FA")
    private val mutedColor = Color.parseColor("#8FA0B8")
    private val cyanColor = Color.parseColor("#00E5FF")
    private val emeraldColor = Color.parseColor("#00E676")
    private val amberColor = Color.parseColor("#FFB300")
    private val violetColor = Color.parseColor("#A855F7")
    private val coralColor = Color.parseColor("#FF5252")

    private lateinit var prefs: android.content.SharedPreferences
    private val executor = Executors.newCachedThreadPool()
    private val handler = Handler(Looper.getMainLooper())

    private val stations = mutableListOf<StationEntry>()
    private val stationViews = LinkedHashMap<String, View>()
    private val stationWebViews = LinkedHashMap<String, WebView>()
    private var activeStationId: String = "local-term"

    private lateinit var statusPill: TextView
    private lateinit var stationPickerBtn: TextView
    private lateinit var cursorToggleBtn: TextView
    private lateinit var keysToggleBtn: TextView

    private lateinit var stageContainer: FrameLayout
    private lateinit var terminalWebView: WebView
    private lateinit var desktopPanel: LinearLayout
    private lateinit var desktopWebView: WebView
    private lateinit var labsUrlBar: LinearLayout
    private lateinit var labsUrlInput: EditText
    private lateinit var labsKeepAliveBtn: TextView

    private lateinit var stationMenuOverlay: FrameLayout
    private lateinit var stationListBox: LinearLayout

    private lateinit var cursorLayer: FrameLayout
    private lateinit var cursorPointer: TextView
    private lateinit var trackpadDock: LinearLayout
    private lateinit var dragLockBtn: TextView

    private lateinit var keyboardDock: LinearLayout
    private lateinit var fnRow: HorizontalScrollView
    private lateinit var textInjectInput: EditText
    private lateinit var ctrlBtn: TextView
    private lateinit var altBtn: TextView
    private lateinit var shiftBtn: TextView

    private var cursorMode: Boolean = false
    private var keysVisible: Boolean = true
    private var fnVisible: Boolean = false
    private var ctrlSticky: Boolean = false
    private var altSticky: Boolean = false
    private var shiftSticky: Boolean = false
    private var labsKeepAlive: Boolean = true
    private var dragLocked: Boolean = false

    private var cursorX: Float = 400f
    private var cursorY: Float = 450f
    private var lastTrackX: Float = 0f
    private var lastTrackY: Float = 0f
    private var trackDownX: Float = 0f
    private var trackDownY: Float = 0f
    private var trackMoved: Boolean = false

    private val statusTicker = object : Runnable {
        override fun run() {
            refreshHeaderStatus()
            val cur = currentStation()
            if (labsKeepAlive && cur != null && (cur.kind == "lab" || cur.kind == "portal")) {
                runLabsKeepAliveTick(stationWebViews[cur.id])
            }
            handler.postDelayed(this, 4000L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = getSharedPreferences("ag_workstation", MODE_PRIVATE)

        window.statusBarColor = barColor
        window.navigationBarColor = barColor
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 902)
            }
        }
        WorkstationKeepaliveService.start(this)

        loadSavedStations()
        buildUi()
        syncStationsFromBridge()

        val requested = intent?.getStringExtra(WorkstationKeepaliveService.EXTRA_TAB)
        val initialId = when (requested) {
            "desktop" -> "local-desk"
            "labs" -> "ubuntu-tty"
            else -> prefs.getString("last_station_id", "local-term") ?: "local-term"
        }
        selectStation(if (stations.any { it.id == initialId }) initialId else "local-term")
        handler.post(statusTicker)
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        val reqTab = intent?.getStringExtra(WorkstationKeepaliveService.EXTRA_TAB)
        if (reqTab == "desktop") selectStation("local-desk")
        else if (reqTab == "terminal") selectStation("local-term")
    }

    override fun onDestroy() {
        handler.removeCallbacks(statusTicker)
        executor.shutdownNow()
        super.onDestroy()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.action == KeyEvent.ACTION_DOWN && (ctrlSticky || altSticky)) {
            val uni = event.unicodeChar
            if (ctrlSticky && uni in 'a'.code..'z'.code || uni in 'A'.code..'Z'.code) {
                val ch = uni.toChar()
                sendCtrlCombo(ch, event.keyCode)
                return true
            }
            if (ctrlSticky && event.keyCode in KeyEvent.KEYCODE_A..KeyEvent.KEYCODE_Z) {
                val ch = ('a'.code + (event.keyCode - KeyEvent.KEYCODE_A)).toChar()
                sendCtrlCombo(ch, event.keyCode)
                return true
            }
        }
        return super.dispatchKeyEvent(event)
    }

    private fun isTerminalStation(): Boolean = currentStation()?.kind == "terminal"

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (stationMenuOverlay.visibility == View.VISIBLE) {
            stationMenuOverlay.visibility = View.GONE
            return
        }
        val wv = activeTargetWebView()
        if (!isTerminalStation() && wv.canGoBack()) {
            wv.goBack()
            return
        }
        moveTaskToBack(true)
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun pillBg(fill: Int, stroke: Int, radiusDp: Int = 999): GradientDrawable =
        GradientDrawable().apply {
            setColor(fill)
            setStroke(dp(1), stroke)
            cornerRadius = dp(radiusDp).toFloat()
        }

    private fun makePill(label: String, fg: Int = textColor, fill: Int = cardColor, stroke: Int = borderColor, onClick: (() -> Unit)? = null): TextView =
        TextView(this).apply {
            text = label
            setTextColor(fg)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            typeface = Typeface.DEFAULT_BOLD
            background = pillBg(fill, stroke)
            setPadding(dp(10), dp(6), dp(10), dp(6))
            gravity = Gravity.CENTER
            isSingleLine = true
            if (onClick != null) setOnClickListener { onClick() }
        }

    private fun makeKeyBtn(label: String, onClick: () -> Unit): TextView =
        TextView(this).apply {
            text = label
            setTextColor(textColor)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            typeface = Typeface.MONOSPACE
            background = pillBg(Color.parseColor("#20273B"), borderColor, 8)
            setPadding(dp(9), dp(7), dp(9), dp(7))
            gravity = Gravity.CENTER
            isSingleLine = true
            setOnClickListener { onClick() }
        }

    private fun defaultStations(): List<StationEntry> = listOf(
        StationEntry("local-term", "Local Terminal", "terminal", "ws://127.0.0.1:8796/ws/pty?session=main&shell=linux"),
        StationEntry("local-desk", "Local Desktop", "desktop", "http://127.0.0.1:8792/"),
        StationEntry("ubuntu-tty", "Ubuntu 24.04 TTY", "terminal", "ws://127.0.0.1:8796/ws/pty?session=ubuntu&shell=ubuntu-sh"),
        StationEntry("ubuntu-gui", "Ubuntu 24.04 GUI", "desktop", "http://127.0.0.1:8797/"),
        StationEntry("kali-tty", "Kali Pentest", "terminal", "ws://127.0.0.1:8796/ws/pty?session=kali&shell=kali-sh"),
        StationEntry("101labs", "101Labs Portal", "portal", "https://www.101labs.net/")
    )

    private fun loadSavedStations() {
        stations.clear()
        val defaultsById = defaultStations().associateBy { it.id }
        val raw = prefs.getString("stations_json", null)
        var migrated = false
        if (!raw.isNullOrBlank()) {
            runCatching {
                val arr = JSONArray(raw)
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    val id = o.optString("id")
                    val name = o.optString("name", id)
                    val kind = o.optString("kind", "lab")
                    val url = o.optString("url")
                    if (id.isNotBlank() && url.isNotBlank()) {
                        if (id in listOf("ubuntu-tty", "ubuntu-gui", "kali-tty") && url.contains("membersvm.com")) {
                            defaultsById[id]?.let { stations += it.copy() }
                            migrated = true
                        } else {
                            stations += StationEntry(id, name, kind, url)
                        }
                    }
                }
            }
        }
        if (stations.isEmpty()) {
            stations.addAll(defaultStations())
            saveStationsLocal()
        } else if (migrated) {
            saveStationsLocal()
        }
    }

    private fun saveStationsLocal() {
        val arr = JSONArray()
        for (s in stations) {
            arr.put(JSONObject().apply {
                put("id", s.id)
                put("name", s.name)
                put("kind", s.kind)
                put("url", s.url)
            })
        }
        prefs.edit().putString("stations_json", arr.toString()).apply()
    }

    private fun currentStation(): StationEntry? = stations.firstOrNull { it.id == activeStationId }

    private fun buildUi() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(bgColor)
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            setOnApplyWindowInsetsListener { v, insets ->
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val ins = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                    v.setPadding(ins.left, ins.top, ins.right, ins.bottom)
                } else {
                    @Suppress("DEPRECATION")
                    v.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop, insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                }
                insets
            }
        }

        // 1. Top Header Bar with Station Switcher Menu
        val headerScroll = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            setBackgroundColor(barColor)
        }
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
        }
        val lpGap = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            marginEnd = dp(6)
        }

        statusPill = makePill("WS", amberColor) { requestBatteryOptOutIfNeeded() }
        stationPickerBtn = makePill("Station: Local Terminal ▾", cyanColor, Color.parseColor("#0D2F3B"), cyanColor) {
            toggleStationMenu(true)
        }
        val quickTerm = makePill("Term") { selectStation("local-term") }
        val quickKali = makePill("Kali", violetColor) { selectStation("kali-tty") }
        val quickDesk = makePill("Desk") { selectStation("local-desk") }
        cursorToggleBtn = makePill("Cursor") { toggleCursorMode() }
        keysToggleBtn = makePill("Keys", cyanColor, Color.parseColor("#0D2F3B"), cyanColor) { toggleKeyboardDock() }
        val softKbdBtn = makePill("IME") { openSoftKeyboard() }

        header.addView(statusPill, lpGap)
        header.addView(stationPickerBtn, lpGap)
        header.addView(quickTerm, lpGap)
        header.addView(quickKali, lpGap)
        header.addView(quickDesk, lpGap)
        header.addView(cursorToggleBtn, lpGap)
        header.addView(keysToggleBtn, lpGap)
        header.addView(softKbdBtn, lpGap)
        headerScroll.addView(header)
        root.addView(headerScroll)

        // 2. Lab URL & Quick Controls Bar (visible when a Lab/Portal station is active)
        labsUrlBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#101420"))
            setPadding(dp(8), dp(5), dp(8), dp(5))
            visibility = View.GONE
        }
        labsUrlInput = EditText(this).apply {
            hint = "https://membersvm.com/session/... or https://www.101labs.net/"
            setTextColor(textColor)
            setHintTextColor(mutedColor)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            background = pillBg(bgColor, borderColor, 8)
            setPadding(dp(8), dp(5), dp(8), dp(5))
            isSingleLine = true
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_GO
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_GO) {
                    loadLabUrlInActive(text.toString().trim())
                    true
                } else false
            }
        }
        val goBtn = makePill("Go", cyanColor) { loadLabUrlInActive(labsUrlInput.text.toString().trim()) }
        val reloadBtn = makePill("↻") { activeTargetWebView().reload() }
        labsKeepAliveBtn = makePill("Alive", emeraldColor) {
            labsKeepAlive = !labsKeepAlive
            labsKeepAliveBtn.text = if (labsKeepAlive) "Alive" else "Idle"
            labsKeepAliveBtn.setTextColor(if (labsKeepAlive) emeraldColor else mutedColor)
        }
        val urlLp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(5) }
        val btnLp = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(4) }
        labsUrlBar.addView(labsUrlInput, urlLp)
        labsUrlBar.addView(goBtn, btnLp)
        labsUrlBar.addView(reloadBtn, btnLp)
        labsUrlBar.addView(labsKeepAliveBtn)
        root.addView(labsUrlBar)

        // 3. Stage Container (holds persistent Views for Terminal, Desktop, and each Lab Station + Cursor + Station Switcher Menu)
        stageContainer = FrameLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            setBackgroundColor(bgColor)
        }

        terminalWebView = createTerminalWebView("session=main&shell=linux")
        val (deskPanel, deskWv) = createDesktopPanelFor(
            apiKind = "desktop",
            url = "http://127.0.0.1:8792/",
            startLabel = "Start Desktop",
            stopLabel = "Stop Desktop"
        )
        desktopPanel = deskPanel
        desktopWebView = deskWv
        stationViews["local-term"] = terminalWebView
        stationWebViews["local-term"] = terminalWebView
        stationViews["local-desk"] = desktopPanel
        stationWebViews["local-desk"] = desktopWebView

        stageContainer.addView(terminalWebView, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        stageContainer.addView(desktopPanel, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        // Virtual Cursor Pointer Layer
        cursorLayer = FrameLayout(this).apply {
            visibility = View.GONE
            isClickable = false
            isFocusable = false
        }
        cursorPointer = TextView(this).apply {
            text = "↖"
            setTextColor(cyanColor)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 22f)
            typeface = Typeface.DEFAULT_BOLD
            setShadowLayer(6f, 0f, 0f, Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            x = cursorX
            y = cursorY
        }
        cursorLayer.addView(cursorPointer)
        stageContainer.addView(cursorLayer, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        // Station Switcher Modal Overlay
        stationMenuOverlay = buildStationMenuOverlay()
        stageContainer.addView(stationMenuOverlay, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        root.addView(stageContainer)

        // 4. Precision Trackpad Dock
        trackpadDock = createTrackpadDock()
        root.addView(trackpadDock)

        // 5. Universal Programmer Keyboard Dock
        keyboardDock = createKeyboardDock()
        root.addView(keyboardDock)

        setContentView(root)
    }

    private fun buildStationMenuOverlay(): FrameLayout {
        val overlay = FrameLayout(this).apply {
            setBackgroundColor(Color.rgb(9, 11, 16))
            visibility = View.GONE
            isClickable = true
            setOnClickListener { toggleStationMenu(false) }
        }
        val scroll = ScrollView(this).apply {
            layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            setPadding(dp(12), dp(12), dp(12), dp(12))
        }
        stationListBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            isClickable = true
        }
        scroll.addView(stationListBox)
        overlay.addView(scroll)
        return overlay
    }

    private fun toggleStationMenu(open: Boolean) {
        if (open) {
            rebuildStationMenuItems()
            stationMenuOverlay.visibility = View.VISIBLE
            stationMenuOverlay.bringToFront()
        } else {
            stationMenuOverlay.visibility = View.GONE
        }
    }

    private fun rebuildStationMenuItems() {
        stationListBox.removeAllViews()
        val gap = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            bottomMargin = dp(8)
        }
        val btnGap = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            marginEnd = dp(6)
        }

        // Header
        val hdr = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val title = TextView(this).apply {
            text = "Station Switcher (${stations.size})"
            setTextColor(cyanColor)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            typeface = Typeface.DEFAULT_BOLD
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        hdr.addView(title)
        hdr.addView(makePill("+ Add Station", emeraldColor) { showAddOrEditStationDialog(null) }, btnGap)
        hdr.addView(makePill("Close", coralColor) { toggleStationMenu(false) })
        stationListBox.addView(hdr, gap)

        // Each Station Card
        for (st in stations) {
            val isActive = st.id == activeStationId
            val card = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = pillBg(if (isActive) Color.parseColor("#112633") else cardColor, if (isActive) cyanColor else borderColor, 14)
                setPadding(dp(12), dp(10), dp(12), dp(10))
                setOnClickListener {
                    selectStation(st.id)
                    toggleStationMenu(false)
                }
            }
            val topRow = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            val nameTv = TextView(this).apply {
                text = st.name
                setTextColor(textColor)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                typeface = Typeface.DEFAULT_BOLD
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            }
            val loaded = stationViews.containsKey(st.id)
            val kindBadge = makePill(
                if (isActive) "ACTIVE" else if (loaded) "${st.kind.uppercase()} • LIVE" else st.kind.uppercase(),
                if (isActive) cyanColor else if (loaded) emeraldColor else mutedColor
            )
            topRow.addView(nameTv)
            topRow.addView(kindBadge)
            card.addView(topRow)

            val urlTv = TextView(this).apply {
                text = st.url
                setTextColor(mutedColor)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
                typeface = Typeface.MONOSPACE
                setPadding(0, dp(4), 0, dp(6))
            }
            card.addView(urlTv)

            val actions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            actions.addView(makePill("Switch", cyanColor) {
                selectStation(st.id)
                toggleStationMenu(false)
            }, btnGap)
            if (st.kind == "lab" || st.kind == "portal") {
                actions.addView(makePill("Edit URL") { showAddOrEditStationDialog(st) }, btnGap)
                actions.addView(makePill("Reload") {
                    selectStation(st.id)
                    stationWebViews[st.id]?.reload()
                    toggleStationMenu(false)
                }, btnGap)
            }
            if (st.id == "local-desk" || st.id == "ubuntu-gui") {
                val apiKind = if (st.id == "ubuntu-gui") "ubuntu-gui" else "desktop"
                val btnTxt = if (st.id == "ubuntu-gui") "Start Ubuntu GUI" else "Start Desktop"
                actions.addView(makePill(btnTxt, emeraldColor) { triggerDesktopAction(apiKind, "start") }, btnGap)
            }
            card.addView(actions)
            stationListBox.addView(card, gap)
        }

        // Cross-App & Sync Row
        val sysRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(4), 0, dp(8))
        }
        sysRow.addView(makePill("Sync Stations", emeraldColor) { pushStationsToBridge() }, btnGap)
        sysRow.addView(makePill("Open Omni", violetColor) { launchPackage("com.antigravity.omni") }, btnGap)
        sysRow.addView(makePill("Open VSCodroid", cyanColor) { launchPackage("com.vscodroid") })
        stationListBox.addView(sysRow)
    }

    private fun showAddOrEditStationDialog(existing: StationEntry?) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(4))
        }
        val nameEt = EditText(this).apply {
            hint = "Station name (e.g. Kali Lab)"
            setText(existing?.name ?: "")
        }
        val urlEt = EditText(this).apply {
            hint = "https://membersvm.com/session/..."
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setText(existing?.url ?: "https://membersvm.com/session/")
        }
        box.addView(nameEt)
        box.addView(urlEt)

        AlertDialog.Builder(this)
            .setTitle(if (existing == null) "Add Station" else "Edit ${existing.name}")
            .setView(box)
            .setPositiveButton("Save") { _, _ ->
                val n = nameEt.text.toString().trim().ifEmpty { "Custom Station" }
                val u = urlEt.text.toString().trim()
                if (u.isNotEmpty()) {
                    if (existing != null) {
                        existing.name = n
                        existing.url = u
                        stationWebViews[existing.id]?.loadUrl(u)
                    } else {
                        val sid = "lab-${System.currentTimeMillis() % 10000}"
                        stations += StationEntry(sid, n, "lab", u)
                        selectStation(sid)
                    }
                    saveStationsLocal()
                    pushStationsToBridge()
                    rebuildStationMenuItems()
                    updateStationPickerLabel()
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun selectStation(stationId: String) {
        val st = stations.firstOrNull { it.id == stationId } ?: stations.first()
        activeStationId = st.id
        prefs.edit().putString("last_station_id", st.id).apply()

        if (!stationViews.containsKey(st.id)) {
            when (st.kind) {
                "terminal" -> {
                    val queryStr = runCatching { Uri.parse(st.url).encodedQuery }.getOrNull().orEmpty()
                    val wv = createTerminalWebView(queryStr)
                    stationViews[st.id] = wv
                    stationWebViews[st.id] = wv
                    val insertIdx = (stageContainer.indexOfChild(cursorLayer)).coerceAtLeast(0)
                    stageContainer.addView(wv, insertIdx, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                }
                "desktop" -> {
                    val apiKind = if (st.id == "ubuntu-gui") "ubuntu-gui" else "desktop"
                    val label = if (st.id == "ubuntu-gui") "Start Ubuntu GUI" else "Start Desktop"
                    val stopLbl = if (st.id == "ubuntu-gui") "Stop GUI" else "Stop Desktop"
                    val (panel, wv) = createDesktopPanelFor(apiKind, st.url, label, stopLbl)
                    stationViews[st.id] = panel
                    stationWebViews[st.id] = wv
                    val insertIdx = (stageContainer.indexOfChild(cursorLayer)).coerceAtLeast(0)
                    stageContainer.addView(panel, insertIdx, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                    triggerDesktopAction(apiKind, "start", wv, st.url)
                }
                else -> {
                    val wv = createLabWebView(st)
                    stationViews[st.id] = wv
                    stationWebViews[st.id] = wv
                    val insertIdx = (stageContainer.indexOfChild(cursorLayer)).coerceAtLeast(0)
                    stageContainer.addView(wv, insertIdx, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                }
            }
        }

        for ((id, view) in stationViews) {
            view.visibility = if (id == st.id) View.VISIBLE else View.GONE
        }

        val isLab = st.kind == "lab" || st.kind == "portal"
        labsUrlBar.visibility = if (isLab) View.VISIBLE else View.GONE
        if (isLab) {
            labsUrlInput.setText(stationWebViews[st.id]?.url ?: st.url)
        }
        updateStationPickerLabel()

        val wv = activeTargetWebView()
        wv.requestFocus()
        if (st.kind == "terminal") {
            wv.evaluateJavascript("window.__wsFocus && window.__wsFocus();", null)
        }
    }

    private fun updateStationPickerLabel() {
        val name = currentStation()?.name ?: "Station"
        stationPickerBtn.text = "$name ▾"
    }

    private fun createTerminalWebView(queryStr: String = ""): WebView = WebView(this).apply {
        setBackgroundColor(bgColor)
        isFocusable = true
        isFocusableInTouchMode = true
        settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = true
            mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
            builtInZoomControls = false
            displayZoomControls = false
        }
        addJavascriptInterface(object {
            @JavascriptInterface
            fun getBridgeToken(): String = prefs.getString("ws_bridge_token", "") ?: ""

            @JavascriptInterface
            fun setBridgeToken(token: String) {
                prefs.edit().putString("ws_bridge_token", token.trim()).apply()
                syncStationsFromBridge()
            }

            @JavascriptInterface
            fun getClipboardText(): String {
                val cb = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                return cb.primaryClip?.getItemAt(0)?.coerceToText(this@WorkstationActivity)?.toString().orEmpty()
            }
        }, "WorkstationNative")
        webViewClient = WebViewClient()
        webChromeClient = WebChromeClient()
        val targetUrl = if (queryStr.isNotBlank()) "file:///android_asset/terminal.html?$queryStr" else "file:///android_asset/terminal.html"
        loadUrl(targetUrl)
    }

    private fun createDesktopPanelFor(apiKind: String, url: String, startLabel: String, stopLabel: String): Pair<LinearLayout, WebView> {
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        var dWebViewRef: WebView? = null
        val barScroll = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            setBackgroundColor(Color.parseColor("#101420"))
        }
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(5), dp(8), dp(5))
        }
        val gap = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            marginEnd = dp(6)
        }
        bar.addView(makePill(startLabel, emeraldColor) { triggerDesktopAction(apiKind, "start", dWebViewRef, url) }, gap)
        bar.addView(makePill("Reload VNC", cyanColor) { dWebViewRef?.loadUrl(url) }, gap)
        bar.addView(makePill(stopLabel) { triggerDesktopAction(apiKind, "stop", dWebViewRef, url) }, gap)
        barScroll.addView(bar)
        wrap.addView(barScroll)

        val dWv = WebView(this).apply {
            setBackgroundColor(bgColor)
            isFocusable = true
            isFocusableInTouchMode = true
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                useWideViewPort = true
                loadWithOverviewMode = true
                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
            }
            webViewClient = WebViewClient()
            webChromeClient = WebChromeClient()
            loadUrl(url)
        }
        dWebViewRef = dWv
        wrap.addView(dWv, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        return wrap to dWv
    }

    private fun createLabWebView(station: StationEntry): WebView = WebView(this).apply {
        setBackgroundColor(bgColor)
        isFocusable = true
        isFocusableInTouchMode = true
        settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            @Suppress("DEPRECATION")
            databaseEnabled = true
            useWideViewPort = true
            loadWithOverviewMode = true
            builtInZoomControls = true
            displayZoomControls = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        }
        CookieManager.getInstance().setAcceptCookie(true)
        CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
        webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, url: String?) {
                if (!url.isNullOrBlank() && activeStationId == station.id) {
                    labsUrlInput.setText(url)
                }
                if (!url.isNullOrBlank() && url.contains("membersvm.com/session/") && station.id == "101labs") {
                    Toast.makeText(this@WorkstationActivity, "Session URL detected — tap Station ▾ to pin/update", Toast.LENGTH_SHORT).show()
                }
            }
        }
        webChromeClient = WebChromeClient()
        loadUrl(station.url)
    }

    private fun createTrackpadDock(): LinearLayout {
        val dock = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#111624"))
            setPadding(dp(8), dp(6), dp(8), dp(6))
            visibility = View.GONE
        }

        val btnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        val gap = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(4) }
        btnRow.addView(makeKeyBtn("L-Clk") { performMouseClick(MotionEvent.BUTTON_PRIMARY) }, gap)
        btnRow.addView(makeKeyBtn("R-Clk") { performMouseClick(MotionEvent.BUTTON_SECONDARY) }, gap)
        btnRow.addView(makeKeyBtn("M-Clk") { performMouseClick(MotionEvent.BUTTON_TERTIARY) }, gap)
        dragLockBtn = makeKeyBtn("Drag") { toggleDragLock() }
        btnRow.addView(dragLockBtn, gap)
        btnRow.addView(makeKeyBtn("Scr ↑") { performMouseScroll(1.5f) }, gap)
        btnRow.addView(makeKeyBtn("Scr ↓") { performMouseScroll(-1.5f) }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        dock.addView(btnRow)

        val pad = TextView(this).apply {
            text = "TRACKPAD • Slide to move cursor • Tap = Click"
            setTextColor(mutedColor)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            gravity = Gravity.CENTER
            background = pillBg(Color.parseColor("#0A0D16"), cyanColor, 12)
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(80))
            setOnTouchListener { _, ev -> handleTrackpadTouch(ev) }
        }
        dock.addView(pad)
        return dock
    }

    private fun createKeyboardDock(): LinearLayout {
        val dock = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(barColor)
            setPadding(dp(6), dp(5), dp(6), dp(6))
        }

        val row1Scroll = HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false }
        val row1 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val gap = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(4) }

        ctrlBtn = makeKeyBtn("CTRL") { toggleModifier("ctrl") }
        altBtn = makeKeyBtn("ALT") { toggleModifier("alt") }
        shiftBtn = makeKeyBtn("SHIFT") { toggleModifier("shift") }

        row1.addView(makeKeyBtn("ESC") { sendKeyAction(KeyEvent.KEYCODE_ESCAPE, "\u001b") }, gap)
        row1.addView(makeKeyBtn("TAB") { sendKeyAction(KeyEvent.KEYCODE_TAB, "\t") }, gap)
        row1.addView(ctrlBtn, gap)
        row1.addView(altBtn, gap)
        row1.addView(shiftBtn, gap)
        row1.addView(makeKeyBtn("←") { sendKeyAction(KeyEvent.KEYCODE_DPAD_LEFT, "\u001b[D") }, gap)
        row1.addView(makeKeyBtn("↓") { sendKeyAction(KeyEvent.KEYCODE_DPAD_DOWN, "\u001b[B") }, gap)
        row1.addView(makeKeyBtn("↑") { sendKeyAction(KeyEvent.KEYCODE_DPAD_UP, "\u001b[A") }, gap)
        row1.addView(makeKeyBtn("→") { sendKeyAction(KeyEvent.KEYCODE_DPAD_RIGHT, "\u001b[C") }, gap)
        row1.addView(makeKeyBtn("HOME") { sendKeyAction(KeyEvent.KEYCODE_MOVE_HOME, "\u001b[H") }, gap)
        row1.addView(makeKeyBtn("END") { sendKeyAction(KeyEvent.KEYCODE_MOVE_END, "\u001b[F") }, gap)
        row1.addView(makeKeyBtn("PGUP") { sendKeyAction(KeyEvent.KEYCODE_PAGE_UP, "\u001b[5~") }, gap)
        row1.addView(makeKeyBtn("PGDN") { sendKeyAction(KeyEvent.KEYCODE_PAGE_DOWN, "\u001b[6~") }, gap)
        row1.addView(makeKeyBtn("DEL") { sendKeyAction(KeyEvent.KEYCODE_FORWARD_DEL, "\u001b[3~") }, gap)
        row1.addView(makeKeyBtn("ENTER") { sendKeyAction(KeyEvent.KEYCODE_ENTER, "\r") }, gap)
        row1Scroll.addView(row1)
        dock.addView(row1Scroll)

        val row2Scroll = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            setPadding(0, dp(4), 0, 0)
        }
        val row2 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        row2.addView(makeKeyBtn("^C") { sendCtrlCombo('c', KeyEvent.KEYCODE_C) }, gap)
        row2.addView(makeKeyBtn("^D") { sendCtrlCombo('d', KeyEvent.KEYCODE_D) }, gap)
        row2.addView(makeKeyBtn("^Z") { sendCtrlCombo('z', KeyEvent.KEYCODE_Z) }, gap)
        row2.addView(makeKeyBtn("^L") { sendCtrlCombo('l', KeyEvent.KEYCODE_L) }, gap)
        row2.addView(makeKeyBtn("^A") { sendCtrlCombo('a', KeyEvent.KEYCODE_A) }, gap)
        row2.addView(makeKeyBtn("^E") { sendCtrlCombo('e', KeyEvent.KEYCODE_E) }, gap)
        row2.addView(makeKeyBtn("Paste") { pasteClipboardToActive() }, gap)
        row2.addView(makeKeyBtn("Fn") { toggleFnRow() }, gap)

        textInjectInput = EditText(this).apply {
            hint = "Local key input..."
            setTextColor(textColor)
            setHintTextColor(mutedColor)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            background = pillBg(bgColor, borderColor, 8)
            setPadding(dp(8), dp(5), dp(8), dp(5))
            minWidth = dp(135)
            isSingleLine = true
            imeOptions = EditorInfo.IME_ACTION_SEND
            setOnEditorActionListener { _, actionId, ev ->
                if (actionId == EditorInfo.IME_ACTION_SEND || (ev != null && ev.keyCode == KeyEvent.KEYCODE_ENTER && ev.action == KeyEvent.ACTION_DOWN)) {
                    sendTextInput(true)
                    true
                } else false
            }
        }
        row2.addView(makeKeyBtn("Send↵") { sendTextInput(true) }, gap)
        row2.addView(textInjectInput, gap)
        row2.addView(makeKeyBtn("Send") { sendTextInput(false) }, gap)
        row2Scroll.addView(row2)
        dock.addView(row2Scroll)

        fnRow = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            setPadding(0, dp(4), 0, 0)
            visibility = View.GONE
        }
        val fnInner = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val fSeqs = listOf(
            "F1" to (KeyEvent.KEYCODE_F1 to "\u001bOP"),
            "F2" to (KeyEvent.KEYCODE_F2 to "\u001bOQ"),
            "F3" to (KeyEvent.KEYCODE_F3 to "\u001bOR"),
            "F4" to (KeyEvent.KEYCODE_F4 to "\u001bOS"),
            "F5" to (KeyEvent.KEYCODE_F5 to "\u001b[15~"),
            "F6" to (KeyEvent.KEYCODE_F6 to "\u001b[17~"),
            "F7" to (KeyEvent.KEYCODE_F7 to "\u001b[18~"),
            "F8" to (KeyEvent.KEYCODE_F8 to "\u001b[19~"),
            "F9" to (KeyEvent.KEYCODE_F9 to "\u001b[20~"),
            "F10" to (KeyEvent.KEYCODE_F10 to "\u001b[21~"),
            "F11" to (KeyEvent.KEYCODE_F11 to "\u001b[23~"),
            "F12" to (KeyEvent.KEYCODE_F12 to "\u001b[24~")
        )
        for ((lbl, pair) in fSeqs) {
            fnInner.addView(makeKeyBtn(lbl) { sendKeyAction(pair.first, pair.second) }, gap)
        }
        fnRow.addView(fnInner)
        dock.addView(fnRow)

        return dock
    }

    private fun activeTargetWebView(): WebView =
        stationWebViews[activeStationId] ?: terminalWebView

    private fun toggleCursorMode() {
        cursorMode = !cursorMode
        cursorLayer.visibility = if (cursorMode) View.VISIBLE else View.GONE
        trackpadDock.visibility = if (cursorMode) View.VISIBLE else View.GONE
        cursorToggleBtn.setTextColor(if (cursorMode) cyanColor else textColor)
        cursorToggleBtn.background = pillBg(if (cursorMode) Color.parseColor("#0D2F3B") else cardColor, if (cursorMode) cyanColor else borderColor)
        if (cursorMode) {
            cursorX = (stageContainer.width.takeIf { it > 0 } ?: 800) * 0.5f
            cursorY = (stageContainer.height.takeIf { it > 0 } ?: 900) * 0.45f
            updateCursorVisual()
        }
    }

    private fun toggleKeyboardDock() {
        keysVisible = !keysVisible
        keyboardDock.visibility = if (keysVisible) View.VISIBLE else View.GONE
        keysToggleBtn.setTextColor(if (keysVisible) cyanColor else textColor)
        keysToggleBtn.background = pillBg(if (keysVisible) Color.parseColor("#0D2F3B") else cardColor, if (keysVisible) cyanColor else borderColor)
    }

    private fun toggleFnRow() {
        fnVisible = !fnVisible
        fnRow.visibility = if (fnVisible) View.VISIBLE else View.GONE
    }

    private fun openSoftKeyboard() {
        val imm = getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
        val wv = activeTargetWebView()
        if (isTerminalStation()) {
            wv.requestFocus()
            wv.evaluateJavascript("window.__wsFocus && window.__wsFocus();", null)
            imm.showSoftInput(wv, InputMethodManager.SHOW_IMPLICIT)
        } else {
            if (!keysVisible) toggleKeyboardDock()
            textInjectInput.requestFocus()
            imm.showSoftInput(textInjectInput, InputMethodManager.SHOW_IMPLICIT)
        }
    }

    private fun toggleModifier(which: String) {
        when (which) {
            "ctrl" -> ctrlSticky = !ctrlSticky
            "alt" -> altSticky = !altSticky
            "shift" -> shiftSticky = !shiftSticky
        }
        styleModBtn(ctrlBtn, ctrlSticky)
        styleModBtn(altBtn, altSticky)
        styleModBtn(shiftBtn, shiftSticky)
    }

    private fun styleModBtn(btn: TextView, on: Boolean) {
        btn.setTextColor(if (on) bgColor else textColor)
        btn.background = pillBg(if (on) amberColor else Color.parseColor("#20273B"), if (on) amberColor else borderColor, 8)
    }

    private fun clearStickyModifiers() {
        if (ctrlSticky || altSticky || shiftSticky) {
            ctrlSticky = false
            altSticky = false
            shiftSticky = false
            styleModBtn(ctrlBtn, false)
            styleModBtn(altBtn, false)
            styleModBtn(shiftBtn, false)
        }
    }

    private fun sendCtrlCombo(letter: Char, keyCode: Int) {
        val wv = activeTargetWebView()
        if (isTerminalStation()) {
            val code = (letter.lowercaseChar().code - 'a'.code + 1).toChar().toString()
            wv.evaluateJavascript("window.__wsSendInput && window.__wsSendInput(${JSONObject.quote(code)});", null)
        } else {
            dispatchKeyToWebView(wv, keyCode, KeyEvent.META_CTRL_ON)
        }
        clearStickyModifiers()
    }

    private fun sendKeyAction(keyCode: Int, ansiSeq: String) {
        val wv = activeTargetWebView()
        if (isTerminalStation()) {
            var seq = ansiSeq
            if (altSticky && !seq.startsWith("\u001b")) seq = "\u001b$seq"
            wv.evaluateJavascript("window.__wsSendInput && window.__wsSendInput(${JSONObject.quote(seq)});", null)
        } else {
            var meta = 0
            if (ctrlSticky) meta = meta or KeyEvent.META_CTRL_ON
            if (altSticky) meta = meta or KeyEvent.META_ALT_ON
            if (shiftSticky) meta = meta or KeyEvent.META_SHIFT_ON
            dispatchKeyToWebView(wv, keyCode, meta)
        }
        clearStickyModifiers()
    }

    private fun dispatchKeyToWebView(wv: WebView, keyCode: Int, metaState: Int) {
        val now = SystemClock.uptimeMillis()
        wv.requestFocus()
        wv.dispatchKeyEvent(KeyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, 0, metaState))
        wv.dispatchKeyEvent(KeyEvent(now, now + 15, KeyEvent.ACTION_UP, keyCode, 0, metaState))
    }

    private fun pasteClipboardToActive() {
        val cb = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val txt = cb.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
        if (txt.isEmpty()) return
        injectTextToActive(txt, false)
    }

    private fun sendTextInput(pressEnter: Boolean) {
        val txt = textInjectInput.text.toString()
        if (txt.isEmpty() && !pressEnter) return
        textInjectInput.setText("")
        injectTextToActive(txt, pressEnter)
    }

    private fun injectTextToActive(txt: String, pressEnter: Boolean) {
        val wv = activeTargetWebView()
        if (isTerminalStation()) {
            val payload = if (pressEnter) "$txt\r" else txt
            wv.evaluateJavascript("window.__wsSendInput && window.__wsSendInput(${JSONObject.quote(payload)});", null)
        } else {
            wv.requestFocus()
            val js = """
                (function() {
                    const text = ${JSONObject.quote(txt)};
                    const enter = $pressEnter;
                    const el = document.activeElement;
                    if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) {
                        if (el.isContentEditable) {
                            document.execCommand('insertText', false, text);
                        } else {
                            const start = el.selectionStart ?? el.value.length;
                            const end = el.selectionEnd ?? el.value.length;
                            el.setRangeText(text, start, end, 'end');
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                        }
                        if (enter) {
                            el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
                            el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
                        }
                        return true;
                    }
                    return false;
                })();
            """.trimIndent()
            wv.evaluateJavascript(js) { res ->
                if (res != "true") {
                    val kcm = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD)
                    for (ch in txt) {
                        kcm.getEvents(charArrayOf(ch))?.forEach { wv.dispatchKeyEvent(it) }
                    }
                    if (pressEnter) dispatchKeyToWebView(wv, KeyEvent.KEYCODE_ENTER, 0)
                }
            }
        }
    }

    // ---- Precision Virtual Trackpad & Mouse Injection ----

    private fun updateCursorVisual() {
        val maxW = (stageContainer.width.takeIf { it > 0 } ?: 1080).toFloat() - dp(12)
        val maxH = (stageContainer.height.takeIf { it > 0 } ?: 1200).toFloat() - dp(12)
        cursorX = cursorX.coerceIn(0f, maxW)
        cursorY = cursorY.coerceIn(0f, maxH)
        cursorPointer.x = cursorX
        cursorPointer.y = cursorY
    }

    private fun handleTrackpadTouch(ev: MotionEvent): Boolean {
        when (ev.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                lastTrackX = ev.x
                lastTrackY = ev.y
                trackDownX = ev.x
                trackDownY = ev.y
                trackMoved = false
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                val dx = ev.x - lastTrackX
                val dy = ev.y - lastTrackY
                lastTrackX = ev.x
                lastTrackY = ev.y
                if (abs(ev.x - trackDownX) > 10f || abs(ev.y - trackDownY) > 10f) {
                    trackMoved = true
                }
                val accel = if (abs(dx) + abs(dy) > 18f) 1.85f else 1.25f
                cursorX += dx * accel
                cursorY += dy * accel
                updateCursorVisual()
                if (!isTerminalStation()) {
                    dispatchMouseMotion(if (dragLocked) MotionEvent.ACTION_MOVE else MotionEvent.ACTION_HOVER_MOVE, if (dragLocked) MotionEvent.BUTTON_PRIMARY else 0)
                }
                return true
            }
            MotionEvent.ACTION_UP -> {
                if (!trackMoved) {
                    performMouseClick(MotionEvent.BUTTON_PRIMARY)
                }
                return true
            }
        }
        return false
    }

    private fun toggleDragLock() {
        dragLocked = !dragLocked
        dragLockBtn.setTextColor(if (dragLocked) bgColor else textColor)
        dragLockBtn.background = pillBg(if (dragLocked) amberColor else Color.parseColor("#20273B"), if (dragLocked) amberColor else borderColor, 8)
        if (!isTerminalStation()) {
            if (dragLocked) {
                dispatchMouseMotion(MotionEvent.ACTION_DOWN, MotionEvent.BUTTON_PRIMARY)
            } else {
                dispatchMouseMotion(MotionEvent.ACTION_UP, 0)
            }
        }
    }

    private fun performMouseClick(button: Int) {
        if (isTerminalStation()) {
            activeTargetWebView().requestFocus()
            return
        }
        val wv = activeTargetWebView()
        val coords = targetCoordsForWebView(wv)
        val now = SystemClock.uptimeMillis()
        if (button == MotionEvent.BUTTON_PRIMARY) {
            dispatchMouseMotionOn(wv, coords.first, coords.second, MotionEvent.ACTION_DOWN, button, now)
            dispatchMouseMotionOn(wv, coords.first, coords.second, MotionEvent.ACTION_UP, 0, now + 25)
        } else {
            dispatchMouseMotionOn(wv, coords.first, coords.second, MotionEvent.ACTION_DOWN, button, now)
            dispatchMouseMotionOn(wv, coords.first, coords.second, MotionEvent.ACTION_BUTTON_PRESS, button, now + 5)
            dispatchMouseMotionOn(wv, coords.first, coords.second, MotionEvent.ACTION_BUTTON_RELEASE, 0, now + 25)
            dispatchMouseMotionOn(wv, coords.first, coords.second, MotionEvent.ACTION_UP, 0, now + 30)
        }
    }

    private fun performMouseScroll(vScroll: Float) {
        if (isTerminalStation()) {
            val lines = if (vScroll > 0) -4 else 4
            activeTargetWebView().evaluateJavascript("window.__wsScrollLines && window.__wsScrollLines($lines);", null)
            return
        }
        val wv = activeTargetWebView()
        val coords = targetCoordsForWebView(wv)
        val now = SystemClock.uptimeMillis()
        val props = arrayOf(MotionEvent.PointerProperties().apply {
            id = 0
            toolType = MotionEvent.TOOL_TYPE_MOUSE
        })
        val pCoords = arrayOf(MotionEvent.PointerCoords().apply {
            x = coords.first
            y = coords.second
            setAxisValue(MotionEvent.AXIS_VSCROLL, vScroll)
        })
        val ev = MotionEvent.obtain(now, now, MotionEvent.ACTION_SCROLL, 1, props, pCoords, 0, 0, 1f, 1f, 0, 0, InputDevice.SOURCE_MOUSE, 0)
        wv.dispatchGenericMotionEvent(ev)
        ev.recycle()
    }

    private fun dispatchMouseMotion(action: Int, buttonState: Int) {
        val wv = activeTargetWebView()
        val coords = targetCoordsForWebView(wv)
        dispatchMouseMotionOn(wv, coords.first, coords.second, action, buttonState, SystemClock.uptimeMillis())
    }

    private fun targetCoordsForWebView(wv: WebView): Pair<Float, Float> {
        val wvLoc = IntArray(2)
        val stLoc = IntArray(2)
        wv.getLocationOnScreen(wvLoc)
        stageContainer.getLocationOnScreen(stLoc)
        val lx = (cursorX - (wvLoc[0] - stLoc[0])).coerceIn(0f, (wv.width.takeIf { it > 0 } ?: 1080).toFloat())
        val ly = (cursorY - (wvLoc[1] - stLoc[1])).coerceIn(0f, (wv.height.takeIf { it > 0 } ?: 1200).toFloat())
        return lx to ly
    }

    private fun dispatchMouseMotionOn(wv: WebView, xPos: Float, yPos: Float, action: Int, buttonState: Int, timeMs: Long) {
        val props = arrayOf(MotionEvent.PointerProperties().apply {
            id = 0
            toolType = MotionEvent.TOOL_TYPE_MOUSE
        })
        val pCoords = arrayOf(MotionEvent.PointerCoords().apply {
            x = xPos
            y = yPos
        })
        val ev = MotionEvent.obtain(timeMs, timeMs, action, 1, props, pCoords, 0, buttonState, 1f, 1f, 0, 0, InputDevice.SOURCE_MOUSE, 0)
        if (action == MotionEvent.ACTION_HOVER_MOVE || action == MotionEvent.ACTION_BUTTON_PRESS || action == MotionEvent.ACTION_BUTTON_RELEASE) {
            wv.dispatchGenericMotionEvent(ev)
        } else {
            wv.dispatchTouchEvent(ev)
        }
        ev.recycle()
    }

    // ---- Backend & Station Sync Actions ----

    private fun loadLabUrlInActive(raw: String) {
        val url = if (raw.startsWith("http://") || raw.startsWith("https://")) raw else "https://$raw"
        labsUrlInput.setText(url)
        currentStation()?.let {
            it.url = url
            saveStationsLocal()
        }
        activeTargetWebView().loadUrl(url)
    }

    private fun runLabsKeepAliveTick(wv: WebView?) {
        wv?.evaluateJavascript(
            "(function(){try{window.dispatchEvent(new Event('mousemove'));if(document.body)document.body.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:10,clientY:10}));}catch(_){}})();",
            null
        )
    }

    private fun syncStationsFromBridge() {
        val token = prefs.getString("ws_bridge_token", "").orEmpty()
        if (token.isBlank()) return
        executor.execute {
            runCatching {
                val conn = (URL("http://127.0.0.1:8796/api/stations").openConnection() as HttpURLConnection).apply {
                    connectTimeout = 2000
                    readTimeout = 2000
                    setRequestProperty("Authorization", "Bearer $token")
                }
                if (conn.responseCode == 200) {
                    val raw = BufferedReader(InputStreamReader(conn.inputStream)).use { it.readText() }
                    val arr = JSONObject(raw).optJSONArray("stations")
                    if (arr != null && arr.length() > 0) {
                        val next = mutableListOf<StationEntry>()
                        for (i in 0 until arr.length()) {
                            val o = arr.getJSONObject(i)
                            next += StationEntry(o.getString("id"), o.getString("name"), o.optString("kind", "lab"), o.getString("url"))
                        }
                        handler.post {
                            stations.clear()
                            stations.addAll(next)
                            saveStationsLocal()
                            updateStationPickerLabel()
                        }
                    }
                }
                conn.disconnect()
            }
        }
    }

    private fun pushStationsToBridge() {
        val token = prefs.getString("ws_bridge_token", "").orEmpty()
        if (token.isBlank()) return
        executor.execute {
            runCatching {
                val arr = JSONArray()
                for (s in stations) {
                    arr.put(JSONObject().apply {
                        put("id", s.id)
                        put("name", s.name)
                        put("kind", s.kind)
                        put("url", s.url)
                    })
                }
                val payload = JSONObject().put("stations", arr).toString().toByteArray()
                val conn = (URL("http://127.0.0.1:8796/api/stations").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 2000
                    readTimeout = 2000
                    doOutput = true
                    setRequestProperty("Authorization", "Bearer $token")
                    setRequestProperty("Content-Type", "application/json")
                }
                conn.outputStream.use { it.write(payload) }
                conn.responseCode
                conn.disconnect()
            }
        }
    }

    private fun launchPackage(pkg: String) {
        val launch = packageManager.getLaunchIntentForPackage(pkg)
        if (launch != null) {
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(launch)
        } else {
            Toast.makeText(this, "App not installed: $pkg", Toast.LENGTH_SHORT).show()
        }
    }

    private fun triggerDesktopAction(apiKind: String, action: String, targetWv: WebView? = null, targetUrl: String = "http://127.0.0.1:8792/") {
        val token = prefs.getString("ws_bridge_token", "").orEmpty()
        if (token.isBlank()) {
            Toast.makeText(this, "Set ws-bridge token in Local Terminal -> Token first", Toast.LENGTH_SHORT).show()
            selectStation("local-term")
            return
        }
        executor.execute {
            try {
                val conn = (URL("http://127.0.0.1:8796/api/$apiKind/$action").openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    connectTimeout = 5000
                    readTimeout = 30000
                    doOutput = true
                    setRequestProperty("Authorization", "Bearer $token")
                    setRequestProperty("Content-Type", "application/json")
                }
                conn.outputStream.use { it.write("{}".toByteArray()) }
                val code = conn.responseCode
                conn.disconnect()
                handler.post {
                    if (code == 200 && action == "start") {
                        (targetWv ?: desktopWebView).loadUrl(targetUrl)
                    }
                    Toast.makeText(this, "$apiKind $action -> HTTP $code", Toast.LENGTH_SHORT).show()
                }
            } catch (t: Throwable) {
                handler.post {
                    Toast.makeText(this, "$apiKind error: ${t.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun refreshHeaderStatus() {
        val online = WorkstationBridgeState.bridgeOnline
        val desk = WorkstationBridgeState.desktopOnline
        statusPill.text = when {
            online && desk -> "WS+Desk"
            online -> "WS :8796"
            else -> "WS Off"
        }
        statusPill.setTextColor(if (online) emeraldColor else amberColor)
    }

    private fun requestBatteryOptOutIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            if (!pm.isIgnoringBatteryOptimizations(packageName)) {
                runCatching {
                    startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
                }
                return
            }
        }
        Toast.makeText(this, "Bridge=${WorkstationBridgeState.bridgeOnline} • Desktop=${WorkstationBridgeState.desktopOnline}", Toast.LENGTH_SHORT).show()
    }
}
