package io.github.zubaerahmed13.haul

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.net.http.SslError
import android.os.Bundle
import android.os.Message
import android.os.SystemClock
import android.text.InputType
import android.text.TextUtils
import android.util.Base64
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.ServiceWorkerController
import android.webkit.SslErrorHandler
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.ArrayAdapter
import android.widget.AutoCompleteTextView
import android.widget.Button
import android.widget.EditText
import android.widget.Filter
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.CheckBox
import android.widget.ImageView
import android.widget.PopupWindow
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.webkit.ProfileStore
import androidx.webkit.WebSettingsCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Locale
import kotlin.concurrent.thread

/** A browser that notices which videos, sounds and files a page loads. */
class BrowserActivity : Activity() {
    companion object {
        var current: BrowserActivity? = null
        private const val PRIVATE = "private"
        private val ENGINES = linkedMapOf("DuckDuckGo" to "https://duckduckgo.com/?q=", "Startpage" to "https://www.startpage.com/do/search?q=",
            "Brave Search" to "https://search.brave.com/search?q=", "Google" to "https://www.google.com/search?q=")
        private const val UPLOAD = 1
        private val MEDIA = Regex("""\.(m3u8|mpd|mp4|webm|m4v|mov|mkv|mp3|m4a|flac|ogg)$""", RegexOption.IGNORE_CASE)
        private val PIECE = Regex("""(?:^|[/_.-])(?:seg|segment|chunk|frag|init)[\w-]*\.(?:mp4|m4a|webm)$|\.(?:ts|m4s|cmf[va]|aac|vtt)$""", RegexOption.IGNORE_CASE)
        private val KNOWN = Regex("""(^|\.)(youtube\.com|youtu\.be|instagram\.com|tiktok\.com|facebook\.com|fb\.watch|x\.com|twitter\.com|vimeo\.com|dailymotion\.com|reddit\.com|twitch\.tv|soundcloud\.com|pinterest\.com)$""")
        // Video calls in a page could tell your real address in spite of a VPN. A browser for downloading does not need them.
        const val NO_CALLS = "for (const k of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebTransport']) try { Object.defineProperty(window, k, { value: undefined }) } catch {}"
        // What the page itself knows. Android plays a video that it still remembers without announcing it again.
        private const val ASK = "JSON.stringify([...document.querySelectorAll('video,audio')].map(m => ['m', m.currentSrc || m.src]).concat(performance.getEntriesByType('resource').map(r => ['r', r.name])).filter(x => /^https?:/.test(x[1]) && x[1].length < 6000).slice(-800).concat(/html|xml/.test(document.contentType) ? [] : [['t', document.contentType]]))"
        private val LOCAL = Regex("""^[\d.]+$|^localhost$|^\[|\.(local|lan|home|internal|test|localhost|onion|box)$|^[^.]+$""", RegexOption.IGNORE_CASE)
        fun kindOf(url: Uri) = MEDIA.find(url.path ?: "")?.groupValues?.get(1)?.lowercase()
        fun isPiece(url: Uri) = PIECE.containsMatchIn(url.path ?: "")
    }

    private class Found(val url: String, val kind: String, val ref: String)
    private inner class Tab(val web: WebView, val secret: Boolean) {
        var title = "New tab"
        var url = ""
        val found = LinkedHashMap<String, Found>()
        /** The list was already emptied for the page that is just starting. */
        @Volatile var emptied = false
        var desktop = false
        /** From the last time, loaded only when you open this tab. */
        var asleep = ""
        val pages = Pages(web)
        /** The address before Haul made it an encrypted one. */
        var tried = ""
        /** The language that you want to read, while this tab is being translated. */
        var goal = ""
        var type = ""
        /** For the overview of your tabs. Both only live in memory. */
        var icon: Bitmap? = null
        var look: Bitmap? = null
    }

    private val tabs = mutableListOf<Tab>()
    private lateinit var tab: Tab
    private lateinit var holder: FrameLayout
    private lateinit var address: AutoCompleteTextView
    private lateinit var seek: LinearLayout
    private lateinit var body: FrameLayout
    /** The choices for one download, on top of the page. */
    private var sheet: View? = null
    private var sheetWeb: WebView? = null
    private lateinit var count: TextView
    private lateinit var grab: Button
    private lateinit var progress: Line
    private lateinit var bar: LinearLayout
    private lateinit var pill: LinearLayout
    private lateinit var column: LinearLayout
    private lateinit var root: FrameLayout
    private lateinit var homeButton: ImageButton
    private lateinit var siteButton: ImageButton
    private lateinit var tools: List<View>
    private lateinit var findField: EditText
    /** Something that fills the whole window: your tabs, bookmarks or history. */
    private var cover: View? = null
    private var popup: PopupWindow? = null
    private lateinit var blocked: TextView
    private var full: View? = null
    private var fullEnd: WebChromeClient.CustomViewCallback? = null
    private var upload: ValueCallback<Array<Uri>>? = null
    private var signin = ""
    /** Nothing is loaded yet: the VPN is missing, or the engine has not handed out your tabs. */
    private var shut = true
    private var wish: Intent? = null
    private val insecure = HashSet<String>()
    private lateinit var strip: LinearLayout
    private lateinit var stripText: TextView
    private lateinit var stripDo: TextView
    private var translator: Translator? = null
    private var translated: Tab? = null
    private var words = JSONObject()
    private var languages: JSONObject? = null
    private val notNow = HashSet<String>()
    private val ads by lazy { assets.open("ads.txt").bufferedReader().readLines().filter { it.isNotBlank() }.toHashSet() }
    @Volatile private var blockAds = true
    private val watcher: () -> Unit = { applyNetwork() }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    /** The colours: those of the phone, or always the dark ones for a private tab. */
    private class Skin(val top: Int, val pill: Int, val card: Int, val ink: Int, val soft: Int, val line: Int, val accent: Int, val dark: Boolean)
    private val night get() = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK == Configuration.UI_MODE_NIGHT_YES
    private fun skin(secret: Boolean) = if (secret) Skin(0xFF1D1B2E.toInt(), 0xFF332F4D.toInt(), 0xFF2A2740.toInt(), 0xFFEFECFA.toInt(), 0xFFB7B0D1.toInt(), 0xFF443F63.toInt(), 0xFFB9A8FF.toInt(), true)
        else Skin(getColor(R.color.top), getColor(R.color.pill), getColor(R.color.card), getColor(R.color.ink), getColor(R.color.soft), getColor(R.color.line), if (night) 0xFF7DB4F5.toInt() else 0xFF1C5FB0.toInt(), night)
    private val skin get() = skin(!shut && ::tab.isInitialized && tab.secret)

    /** How far a page has loaded: a round line in two parts. */
    private inner class Line : View(this@BrowserActivity) {
        var part = 100
            set(n) { field = n; visibility = if (n < 100) VISIBLE else INVISIBLE; invalidate() }
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        override fun onDraw(c: Canvas) {
            val y = height / 2f
            val x = width * part / 100f
            paint.strokeWidth = height.toFloat()
            paint.strokeCap = Paint.Cap.ROUND
            paint.color = getColor(R.color.buoy)
            c.drawLine(y, y, maxOf(y, x - height * 1.5f), y, paint)
            paint.color = skin.line
            if (x + height * 1.5f < width) c.drawLine(x + height * 1.5f, y, width - y, y, paint)
        }
    }

    private fun shape(color: Int, radius: Int, edge: Int = 0) = GradientDrawable().apply { setColor(color); cornerRadius = dp(radius).toFloat(); if (edge != 0) setStroke(dp(3), edge) }
    private fun touch(under: GradientDrawable?, radius: Int = 0) = RippleDrawable(ColorStateList.valueOf(0x33808CA0), under, if (under == null && radius > 0) shape(Color.WHITE, radius) else null)
    private fun image(icon: Int, tint: Int, name: String, then: (View) -> Unit) = ImageButton(this).apply {
        setImageResource(icon)
        imageTintList = ColorStateList.valueOf(tint)
        contentDescription = name
        background = touch(null)
        setPadding(0, 0, 0, 0)
        setOnClickListener(then)
    }
    private fun text(words: String, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = words
        textSize = size
        setTextColor(color)
        if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        ellipsize = TextUtils.TruncateAt.END
        isSingleLine = true
    }
    private val hues = intArrayOf(0xFF1C5FB0.toInt(), 0xFFC92A57.toInt(), 0xFF0D7565.toInt(), 0xFF8A5A00.toInt(), 0xFF6B4BB8.toInt(), 0xFF2F6F2F.toInt())
    /** The first letter of a site. Asking the site for its picture would tell it that you are looking at your list. */
    private fun badge(name: String, icon: Bitmap? = null): View = if (icon != null) ImageView(this).apply { setImageBitmap(icon) } else TextView(this).apply {
        text = (name.firstOrNull { it.isLetterOrDigit() } ?: '•').uppercase()
        textSize = 13f
        gravity = Gravity.CENTER
        setTextColor(Color.WHITE)
        typeface = Typeface.DEFAULT_BOLD
        includeFontPadding = false
        background = shape(hues[(name.hashCode() and 0x7fffffff) % hues.size], 20)
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        current = this
        blockAds = Engine.prefs().getBoolean("block_ads", true)
        forgetPrivate()  // in case Haul was closed the hard way
        address = AutoCompleteTextView(this).apply {
            hint = "Search or enter an address"
            textSize = 16.5f
            isSingleLine = true
            ellipsize = TextUtils.TruncateAt.END
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            imeOptions = EditorInfo.IME_ACTION_GO or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            setSelectAllOnFocus(true)
            background = null
            setPadding(0, 0, dp(14), 0)
            setOnEditorActionListener { _, _, _ -> go(text.toString()); true }
            threshold = 1
            val hints = Hints()
            setAdapter(hints)
            setOnItemClickListener { _, _, i, _ -> hints.at(i)?.let { load(it) } }
            setOnFocusChangeListener { _, on ->
                if (!shut) setText(if (on) tab.url else short(tab.url))
                tools.forEach { it.visibility = if (on) View.GONE else View.VISIBLE }  // the whole width for what you type
                if (on) grab.visibility = View.GONE else paint()
            }
        }
        count = TextView(this).apply {
            gravity = Gravity.CENTER
            textSize = 12.5f
            typeface = Typeface.DEFAULT_BOLD
            includeFontPadding = false
        }
        val countBox = FrameLayout(this).apply {
            addView(count, FrameLayout.LayoutParams(dp(22), dp(22), Gravity.CENTER))
            contentDescription = "Tabs"
            background = touch(null)
            setOnClickListener { showTabs() }
        }
        homeButton = image(R.drawable.ic_home, 0, "Home") { if (signin.isNotEmpty()) leaveQuietly() else if (!shut) goHome() }
        siteButton = image(R.drawable.ic_find, 0, "About this page") { if (!shut && tab.url.isNotEmpty() && !address.hasFocus()) about() else address.requestFocus() }
        pill = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(siteButton, dp(44), dp(46))
            addView(address, LinearLayout.LayoutParams(0, dp(46), 1f))
        }
        val plus = image(R.drawable.ic_plus, 0, "New tab") { if (!shut) open(null, tab.secret) }
        val more = image(R.drawable.ic_more, 0, "More") { menu() }
        bar = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4), 0, dp(2), 0)
            addView(homeButton, dp(44), dp(60))
            addView(pill, LinearLayout.LayoutParams(0, dp(46), 1f).apply { marginStart = dp(2); marginEnd = dp(2) })
            addView(plus, dp(42), dp(60))
            addView(countBox, dp(42), dp(60))
            addView(more, dp(40), dp(60))
        }
        tools = listOf(homeButton, plus, countBox, more)
        bar.id = View.generateViewId()
        address.dropDownAnchor = bar.id
        address.dropDownWidth = MATCH_PARENT
        progress = Line()
        holder = FrameLayout(this)
        blocked = TextView(this).apply {
            text = "Connect your VPN first.\n\nYou told Haul to use only your VPN or Tor, and this browser would use your normal connection."
            gravity = Gravity.CENTER
            textSize = 17f
            setPadding(dp(32), 0, dp(32), 0)
            setTextColor(getColor(R.color.ink))
            setBackgroundColor(getColor(R.color.ground))
            isClickable = true
        }
        grab = Button(this).apply {
            isAllCaps = false
            textSize = 16f
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(getColor(R.color.buoy_ink))
            setCompoundDrawablesWithIntrinsicBounds(R.drawable.ic_grab, 0, 0, 0)
            compoundDrawablePadding = dp(8)
            setPadding(dp(18), 0, dp(22), 0)
            elevation = dp(6).toFloat()
            stateListAnimator = null
            background = RippleDrawable(ColorStateList.valueOf(0x33000000), GradientDrawable().apply { setColor(getColor(R.color.buoy)); cornerRadius = dp(18).toFloat() }, null)
            setOnClickListener { if (signin.isNotEmpty()) leave() else watching() }
        }
        findField = EditText(this).apply {
            hint = "Find in this page"
            textSize = 16.5f
            isSingleLine = true
            background = null
            imeOptions = EditorInfo.IME_ACTION_SEARCH or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            setOnEditorActionListener { _, _, _ -> tab.web.findNext(true); true }
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
                override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) { if (!shut) tab.web.findAllAsync(s.toString()) }
                override fun afterTextChanged(s: android.text.Editable?) {}
            })
        }
        seek = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            addView(findField, LinearLayout.LayoutParams(0, dp(52), 1f).apply { marginStart = dp(14) })
            addView(image(R.drawable.ic_back, 0, "Previous") { if (!shut) tab.web.findNext(false) }.apply { rotation = 90f }, dp(46), dp(52))
            addView(image(R.drawable.ic_forward, 0, "Next") { if (!shut) tab.web.findNext(true) }.apply { rotation = 90f }, dp(46), dp(52))
            addView(image(R.drawable.ic_close, 0, "Close the search") { endSeek() }, dp(46), dp(52))
        }
        stripText = text("", 15f, 0)
        stripDo = text("", 15f, 0, true).apply { gravity = Gravity.CENTER; setPadding(dp(12), 0, dp(12), 0); background = touch(null, 20) }
        strip = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            addView(image(R.drawable.ic_words, 0, "Translation") {}.apply { isClickable = false; importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }, dp(46), dp(48))
            addView(stripText, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(stripDo, LinearLayout.LayoutParams(WRAP_CONTENT, dp(44)))
            addView(image(R.drawable.ic_close, 0, "Close the translation") { if (words.optString("state") == "offer") notNow.add(words.optString("from")); endWords() }, dp(46), dp(48))
        }
        body = FrameLayout(this).apply {
            addView(holder, MATCH_PARENT, MATCH_PARENT)
            addView(grab, FrameLayout.LayoutParams(WRAP_CONTENT, dp(56), Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, dp(18), dp(20)) })
            addView(blocked, MATCH_PARENT, MATCH_PARENT)
        }
        column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root = FrameLayout(this).apply { addView(column, MATCH_PARENT, MATCH_PARENT) }
        setContentView(root)
        arrange()
        dress()
        Engine.watchers.add(watcher)
        wish = intent
        Shelf.ready = false
        applyNetwork()
        thread(name = "shelf") {
            Engine.post("/api/lock", "{\"history\":true}".toByteArray())
            for (i in 1..150) {
                Shelf.load()
                if (Shelf.ready || isDestroyed) break
                if (Engine.get("/api/brief")?.optBoolean("locked") == true) return@thread runOnUiThread { leaveQuietly() }
                Thread.sleep(200)
            }
            runOnUiThread { if (!isDestroyed) applyNetwork() }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        wish = intent
        start()
    }

    private fun start() {
        val i = wish
        signin = i?.getStringExtra("signin") ?: ""
        if (shut) return
        wish = null
        if (signin.isNotEmpty()) open("https://www.$signin/") else i?.getStringExtra("url")?.let { load(it) }
        paint()
    }

    /** The address bar is at the top, or at the bottom where the thumb is. */
    private fun arrange() {
        column.removeAllViews()
        val low = Engine.prefs().getBoolean("bar_low", false)
        val parts = listOf(bar to WRAP_CONTENT, seek to WRAP_CONTENT, strip to WRAP_CONTENT, progress to dp(4), body to 0)
        for ((v, h) in if (low) parts.reversed() else parts) column.addView(v, LinearLayout.LayoutParams(MATCH_PARENT, h, if (h == 0) 1f else 0f).apply { if (v === progress) { marginStart = dp(8); marginEnd = dp(8) } })
    }

    /** Gives everything around the page its colours. */
    private fun dress() {
        val k = skin
        for (v in listOf(root, bar, seek, strip)) v.setBackgroundColor(k.top)
        stripText.setTextColor(k.ink)
        stripDo.setTextColor(k.accent)
        pill.background = shape(k.pill, 23)
        address.setTextColor(k.ink)
        address.setHintTextColor(k.soft)
        address.setDropDownBackgroundDrawable(shape(k.card, 16))
        findField.setTextColor(k.ink)
        findField.setHintTextColor(k.soft)
        count.setTextColor(k.ink)
        count.background = shape(Color.TRANSPARENT, 6).apply { setStroke(dp(2), k.ink) }
        for (group in listOf(bar, seek, pill, strip)) for (i in 0 until group.childCount) (group.getChildAt(i) as? ImageButton)?.imageTintList = ColorStateList.valueOf(k.ink)
        progress.invalidate()
        edges(k, if (k.dark || Engine.prefs().getBoolean("bar_low", false)) k.top else getColor(R.color.ground))
    }

    /** The clock above and the line below, in colours that you can read there. */
    @Suppress("DEPRECATION")
    private fun edges(k: Skin, low: Int) = window.run {
        statusBarColor = k.top
        navigationBarColor = low
        val light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or if (android.os.Build.VERSION.SDK_INT >= 27) View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR else 0
        decorView.systemUiVisibility = decorView.systemUiVisibility and light.inv() or if (k.dark) 0 else light
    }

    override fun onConfigurationChanged(c: Configuration) {
        super.onConfigurationChanged(c)
        popup?.dismiss()
        uncover()
        body.setBackgroundColor(getColor(R.color.ground))
        blocked.setTextColor(getColor(R.color.ink))
        blocked.setBackgroundColor(getColor(R.color.ground))
        dress()
        if (!shut && tab.url.isEmpty()) home(tab)
    }

    private fun coverWith(v: View) {
        uncover()
        endSheet()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(address.windowToken, 0)
        address.clearFocus()
        cover = v.apply { isClickable = true }
        column.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        root.addView(v, MATCH_PARENT, MATCH_PARENT)
    }

    private fun uncover() {
        cover?.let { root.removeView(it); if (it.tag == "history") Shelf.shut() }
        cover = null
        column.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
        if (::pill.isInitialized) dress()
    }

    private fun endSeek() {
        seek.visibility = View.GONE
        if (!shut) tab.web.clearMatches()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(seek.windowToken, 0)
    }

    /** Pages you know, while you type an address. They never leave this phone. */
    private fun line(title: String, url: String, k: Skin) = LinearLayout(this).apply {
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(18), dp(9), dp(8), dp(9))
        addView(badge(short(url)), dp(30), dp(30))
        addView(LinearLayout(this@BrowserActivity).apply {
            orientation = LinearLayout.VERTICAL
            addView(text(title.ifBlank { short(url) }, 16f, k.ink))
            addView(text(url.substringAfter("://").removePrefix("www."), 13.5f, k.soft))
        }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginStart = dp(16) })
    }

    private inner class Hints : ArrayAdapter<String>(this, 0) {
        private var shown = listOf<Pair<String, String>>()
        fun at(i: Int) = shown.getOrNull(i)?.second
        override fun getCount() = shown.size
        override fun getItem(i: Int) = shown.getOrNull(i)?.second
        override fun getView(i: Int, old: View?, parent: android.view.ViewGroup): View = line(shown.getOrNull(i)?.first ?: "", shown.getOrNull(i)?.second ?: "", skin)
        override fun getFilter() = object : Filter() {
            override fun performFiltering(typed: CharSequence?): FilterResults {
                val words = typed.toString().lowercase().split(' ').filter { it.isNotEmpty() }
                val all = if (words.isEmpty()) listOf() else (pagesOf("marks") + pagesOf("history")).distinctBy { it.second }
                    .filter { p -> words.all { it in (p.first + " " + p.second).lowercase() } }.take(6)
                return FilterResults().apply { values = all; count = all.size }
            }
            @Suppress("UNCHECKED_CAST")
            override fun publishResults(typed: CharSequence?, found: FilterResults?) {
                shown = found?.values as? List<Pair<String, String>> ?: listOf()
                notifyDataSetChanged()
            }
            override fun convertResultToString(value: Any?) = value as? String ?: ""
        }
    }

    // tabs

    private val privatePossible get() = WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)

    /** What sites stored in private tabs. It is gone as soon as the last one is closed. */
    private fun forgetPrivate() {
        if (!privatePossible || PRIVATE !in ProfileStore.getInstance().allProfileNames) return
        try { ProfileStore.getInstance().getProfile(PRIVATE)?.run { cookieManager.removeAllCookies(null); webStorage.deleteAllData() } } catch (_: IllegalStateException) {}
        try { ProfileStore.getInstance().deleteProfile(PRIVATE) } catch (_: IllegalStateException) {}
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun make(secret: Boolean = false): Tab {
        val w = WebView(this)
        if (secret) {
            WebViewCompat.setProfile(w, PRIVATE)  // must come first
            ProfileStore.getInstance().getProfile(PRIVATE)?.serviceWorkerController?.serviceWorkerWebSettings?.blockNetworkLoads = !Engine.browserAllowed
        }
        val t = Tab(w, secret)
        w.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            builtInZoomControls = true
            displayZoomControls = false
            useWideViewPort = true
            loadWithOverviewMode = true
            mediaPlaybackRequiresUserGesture = true
            setSupportMultipleWindows(true)
            setGeolocationEnabled(false)
            safeBrowsingEnabled = !Engine.needVpn  // it asks Google, and past your VPN
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            userAgentString = userAgentString.replace("; wv", "").replace(Regex("""Version/[\d.]+ """), "")
            // Otherwise every website would be told the internal name of this app. Few phones can do this yet.
            if (WebViewFeature.isFeatureSupported(WebViewFeature.REQUESTED_WITH_HEADER_ALLOW_LIST)) WebSettingsCompat.setRequestedWithHeaderOriginAllowList(this, emptySet())
            if (WebViewFeature.isFeatureSupported(WebViewFeature.ALGORITHMIC_DARKENING)) WebSettingsCompat.setAlgorithmicDarkeningAllowed(this, false)
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) WebViewCompat.addDocumentStartJavaScript(w, NO_CALLS, setOf("*"))
        jar(t).setAcceptThirdPartyCookies(w, false)
        w.webViewClient = Client(t)
        w.webChromeClient = Chrome(t)
        if (secret) w.settings.saveFormData = false
        w.setDownloadListener { url, agent, disposition, type, length -> file(t, url, agent, disposition, type, length) }
        w.setOnLongClickListener { pressed(w) }
        w.settings.blockNetworkLoads = !Engine.browserAllowed
        return t
    }

    private fun jar(t: Tab): CookieManager = (if (t.secret) ProfileStore.getInstance().getProfile(PRIVATE)?.cookieManager else null) ?: CookieManager.getInstance()

    private fun open(url: String?, secret: Boolean = false): Tab {
        if (tabs.size >= 12) close(tabs.first { it !== tab })
        val t = make(secret)
        tabs.add(t)
        show(t)
        if (url == null) home(t) else load(url)
        return t
    }

    /** The tabs from the last time, unless you chose to forget everything. */
    private fun wake() {
        for (o in Shelf.tabs.take(11)) tabs.add(make().apply { asleep = o.url; url = asleep; title = o.title })
        if (tabs.isEmpty()) open(null) else show(tabs[Engine.prefs().getInt("tab", 0).coerceIn(tabs.indices)])
    }

    private fun sleep() {
        if (shut) return
        val real = tabs.filter { it.url.startsWith("http") && !it.secret }
        Shelf.keepTabs(real.map { Shelf.Page(it.title, it.url) })
        Engine.prefs().edit().putInt("tab", maxOf(0, real.indexOf(tab))).apply()
    }

    private fun show(t: Tab) {
        if (::tab.isInitialized && tab !== t) { snap(tab); tab.web.onPause(); endSeek(); endSheet() }
        tab = t
        hide()
        showWords()
        progress.part = 100
        dress()
        holder.removeAllViews()
        holder.addView(t.web, MATCH_PARENT, MATCH_PARENT)
        t.web.onResume()
        if (t.asleep.isNotEmpty()) t.asleep.let { t.asleep = ""; t.web.loadUrl(it) }
        paint()
    }

    private fun close(t: Tab) {
        val i = tabs.indexOf(t)
        if (translated === t) endWords(false)
        tabs.remove(t)
        holder.removeView(t.web)
        t.web.destroy()
        if (t.secret && tabs.none { it.secret }) forgetPrivate()
        if (tabs.isEmpty()) open(null) else if (tab === t) show(tabs[maxOf(0, i - 1)]) else paint()
    }

    /** A small picture of the page for the overview. */
    private fun snap(t: Tab) {
        val w = t.web
        if (w.width == 0 || w.parent == null) return
        try {
            val b = Bitmap.createBitmap(420, 480, Bitmap.Config.RGB_565)
            val c = Canvas(b)
            c.drawColor(if (t.url.isEmpty()) skin(t.secret).top else Color.WHITE)
            c.scale(420f / w.width, 420f / w.width)
            c.translate(-w.scrollX.toFloat(), -w.scrollY.toFloat())
            w.draw(c)
            t.look = b
        } catch (_: RuntimeException) {} catch (_: OutOfMemoryError) {}
    }

    private fun showTabs(secret: Boolean = ::tab.isInitialized && tab.secret) {
        if (shut) return
        if (cover == null) snap(tab)
        val k = skin(secret)
        val normal = tabs.count { !it.secret }
        val choose = { icon: View, name: String, on: Boolean, then: () -> Unit ->
            FrameLayout(this).apply {
                contentDescription = name
                isSelected = on
                background = touch(shape(if (on) (if (k.dark) 0xFF5A5380.toInt() else 0xFFC5D9F2.toInt()) else Color.TRANSPARENT, 21))
                addView(icon, FrameLayout.LayoutParams(dp(24), dp(24), Gravity.CENTER))
                setOnClickListener { then() }
            }
        }
        val number = TextView(this).apply {
            text = normal.toString()
            gravity = Gravity.CENTER
            textSize = 12.5f
            typeface = Typeface.DEFAULT_BOLD
            includeFontPadding = false
            setTextColor(k.ink)
            background = shape(Color.TRANSPARENT, 6).apply { setStroke(dp(2), k.ink) }
        }
        val mask = ImageView(this).apply { setImageResource(R.drawable.ic_private); imageTintList = ColorStateList.valueOf(k.ink) }
        val head = FrameLayout(this).apply {
            addView(image(R.drawable.ic_plus, if (k.dark) 0xFF1D1B2E.toInt() else Color.WHITE, "New tab") { uncover(); if (secret) openPrivate() else open(null) }.apply { background = touch(shape(k.accent, 14)) },
                FrameLayout.LayoutParams(dp(46), dp(46), Gravity.START or Gravity.CENTER_VERTICAL).apply { marginStart = dp(14) })
            addView(LinearLayout(this@BrowserActivity).apply {
                background = shape(k.pill, 24)
                setPadding(dp(3), dp(3), dp(3), dp(3))
                addView(choose(number, "Your tabs", !secret) { showTabs(false) }, dp(64), dp(42))
                addView(choose(mask, "Private tabs", secret) { showTabs(true) }, dp(64), dp(42))
            }, FrameLayout.LayoutParams(WRAP_CONTENT, dp(48), Gravity.CENTER))
            addView(image(R.drawable.ic_trash, k.ink, "Close all of these tabs") {
                val gone = tabs.filter { it.secret == secret }
                if (gone.isNotEmpty()) AlertDialog.Builder(this@BrowserActivity).setMessage(if (gone.size == 1) "Close this tab?" else "Close these ${gone.size} tabs?").setNegativeButton("Cancel", null)
                    .setPositiveButton("Close") { _, _ -> gone.forEach { close(it) }; showTabs(false) }.show()
            }, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.END or Gravity.CENTER_VERTICAL).apply { marginEnd = dp(8) })
        }
        val across = if (resources.configuration.screenWidthDp >= 600) 4 else 2
        val gap = dp(6)
        val wide = (resources.displayMetrics.widthPixels - dp(12)) / across - 2 * gap
        val grid = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(6), dp(4), dp(6), dp(24)) }
        val some = tabs.filter { it.secret == secret }
        for (row in some.chunked(across)) grid.addView(LinearLayout(this).apply {
            for (t in row) addView(card(t, k, wide), LinearLayout.LayoutParams(wide, WRAP_CONTENT).apply { setMargins(gap, gap, gap, gap) })
        }, MATCH_PARENT, WRAP_CONTENT)
        if (some.isEmpty()) grid.addView(TextView(this).apply {
            text = if (secret) "No private tabs.\n\nHaul does not remember what you open in one, and the sites forget you when you close the last one." else "No tabs are open."
            textSize = 16.5f
            gravity = Gravity.CENTER
            setTextColor(k.soft)
            setPadding(dp(40), dp(120), dp(40), 0)
        }, MATCH_PARENT, WRAP_CONTENT)
        val page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(k.top)
            addView(head, MATCH_PARENT, dp(64))
            addView(ScrollView(this@BrowserActivity).apply { isVerticalScrollBarEnabled = false; addView(grid) }, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        }
        coverWith(page)
        edges(k, k.top)
    }

    private fun card(t: Tab, k: Skin, wide: Int): View = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        val name = t.title.ifBlank { short(t.url) }.ifBlank { "New tab" }
        contentDescription = name + if (t.secret) ", private tab" else ", tab"
        background = shape(if (t === tab) k.accent else k.card, 18)
        val edge = dp(if (t === tab) 3 else 1)
        setPadding(edge, 0, edge, edge)
        clipToOutline = true
        setOnClickListener { uncover(); show(t) }
        val ink = if (t === tab) (if (k.dark) 0xFF1D1B2E.toInt() else Color.WHITE) else k.ink
        addView(LinearLayout(this@BrowserActivity).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), 0, 0, 0)
            addView(badge(short(t.url).ifBlank { "Haul" }, t.icon), dp(20), dp(20))
            addView(text(name, 14f, ink, true), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginStart = dp(8) })
            addView(image(R.drawable.ic_close, ink, "Close $name") { close(t); if (tabs.any { it.secret == t.secret }) showTabs(t.secret) else showTabs(false) }, dp(40), dp(40))
        }, MATCH_PARENT, dp(40))
        addView(FrameLayout(this@BrowserActivity).apply {
            background = shape(if (t.url.isEmpty()) k.top else if (k.dark) k.pill else Color.WHITE, 15)
            clipToOutline = true
            val b = t.look
            if (b != null) addView(ImageView(this@BrowserActivity).apply { setImageBitmap(b); scaleType = ImageView.ScaleType.FIT_XY }, MATCH_PARENT, MATCH_PARENT)
            else addView(badge(short(t.url).ifBlank { "Haul" }, t.icon), FrameLayout.LayoutParams(dp(44), dp(44), Gravity.CENTER))
        }, MATCH_PARENT, wide * 480 / 420)
    }

    private fun openPrivate() {
        if (privatePossible) open(null, true) else say("Private tabs need a newer “Android System WebView”. Update it in the Play Store.")
    }

    private fun goHome() {
        endSeek()
        endSheet()
        synchronized(tab.found) { tab.found.clear() }
        home(tab)
        paint()
    }

    private fun home(t: Tab) {
        if (translated === t) endWords(false)
        val saved = pagesOf("marks")
        val sites = (saved + listOf("YouTube" to "https://m.youtube.com/", "Instagram" to "https://www.instagram.com/", "TikTok" to "https://www.tiktok.com/",
            "Facebook" to "https://m.facebook.com/", "X" to "https://x.com/", "Reddit" to "https://www.reddit.com/", "Vimeo" to "https://vimeo.com/", "Pinterest" to "https://www.pinterest.com/")).distinctBy { short(it.second) }.take(8)
        val k = skin(t.secret)
        val css = { c: Int -> "#%06X".format(c and 0xFFFFFF) }
        val safe = { x: String -> TextUtils.htmlEncode(x) }
        t.url = ""
        t.icon = null
        t.title = if (t.secret) "Private tab" else "New tab"
        val tiles = sites.joinToString("") { (n, u) -> "<a class=t href=\"${safe(u)}\"><i style=\"background:${css(hues[(short(u).hashCode() and 0x7fffffff) % hues.size])}\">${safe((n.firstOrNull { it.isLetterOrDigit() } ?: '•').uppercase())}</i><span>${safe(n)}</span></a>" }
        val last = if (t.secret) "" else pagesOf("history").filter { p -> sites.none { it.second == p.second } }.take(4).joinToString("") { (n, u) -> "<a class=r href=\"${safe(u)}\"><b>${safe(n)}</b><small>${safe(short(u))}</small></a>" }
        val note = if (t.secret) "<h2>You are in a private tab</h2><p>Haul does not remember what you open here, and the sites forget you when you close the last private tab. They can still see your internet address, unless a VPN hides it.</p><br>" else ""
        t.web.setBackgroundColor(k.top)
        t.web.loadDataWithBaseURL(null, """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>${t.title}</title>
            <style>*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}body{margin:0;padding:9vh 18px 110px;background:${css(k.top)};color:${css(k.ink)};font:16px/1.45 sans-serif}a{color:inherit;text-decoration:none}
            h1{text-align:center;margin:0 0 22px;line-height:0}h1 img{width:210px;height:auto}h2{font-size:18px;margin:26px 0 10px}p{margin:0;color:${css(k.soft)}}
            .s{display:flex;align-items:center;height:58px;border-radius:29px;background:${css(k.pill)};color:${css(k.soft)};padding:0 22px;font-size:17px;margin-bottom:28px}
            .g{display:grid;grid-template-columns:repeat(4,1fr);gap:18px 6px}.t{text-align:center;overflow:hidden}.t i{display:grid;place-items:center;width:54px;height:54px;border-radius:50%;margin:0 auto 7px;color:#fff;font:600 22px sans-serif}
            .t span{display:block;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.c{background:${css(k.card)};border-radius:22px;padding:6px 18px;margin-top:10px}.r{display:block;padding:11px 0;overflow:hidden}.r+.r{border-top:1px solid ${css(k.line)}}
            .r b,.r small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500}.r small{color:${css(k.soft)};font-size:13px}.d{display:block;background:${css(k.card)};border-radius:22px;padding:16px 18px;margin-top:28px;font-weight:500}</style>
            <h1><img alt=Haul src="data:image/webp;base64,${if (k.dark) dark else light}"></h1><a class=s href="haul:search">Search or enter an address</a>$note<div class=g>$tiles</div>
            <a class=d href="haul:downloads">Your downloads</a>${if (last.isEmpty()) "" else "<h2>Visited last</h2><div class=c>$last</div>"}""", "text/html", "utf-8", null)
    }

    private fun picture(file: String) = Base64.encodeToString(assets.open(file).use { it.readBytes() }, Base64.NO_WRAP)
    private val light by lazy { picture("light.webp") }
    private val dark by lazy { picture("dark.webp") }

    // loading

    private fun short(url: String) = Uri.parse(url).host?.removePrefix("www.") ?: ""

    private fun go(text: String) {
        if (shut) return
        val t = text.trim()
        if (t.isEmpty()) return
        val url = when {
            t.startsWith("magnet:") -> return choose(JSONObject().put("page", true).put("url", t))
            Regex("^https?://", RegexOption.IGNORE_CASE).containsMatchIn(t) -> t
            ' ' !in t && Regex("""^[\w-]+(\.[\w-]+)+(:\d+)?([/?#].*)?$""").matches(t) -> "https://$t"
            else -> (ENGINES[Engine.prefs().getString("search", "")] ?: ENGINES.values.first()) + Uri.encode(t)
        }
        load(url)
    }

    private fun load(url: String) {
        endSheet()
        address.dismissDropDown()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(address.windowToken, 0)
        address.clearFocus()
        val better = upgrade(url)
        tab.tried = if (better != null) url else ""
        tab.url = better ?: url
        tab.web.loadUrl(tab.url)
        if (better != null) patience(tab)
        tab.web.requestFocus()
        paint()
    }

    /** The encrypted address for one without encryption, except for devices in your own network. */
    private fun upgrade(url: String): String? {
        val u = Uri.parse(url)
        val host = u.host ?: return null
        if (u.scheme?.lowercase() != "http" || u.port != -1 || host in insecure || LOCAL.containsMatchIn(host)) return null
        return "https" + url.substring(4)
    }

    /** Some old sites do not even say no to an encrypted connection. */
    private fun patience(t: Tab) { val url = t.tried; t.web.postDelayed({ if (t.tried == url && t in tabs && t.web.progress <= 10) { t.web.stopLoading(); plain(t) } }, 9000) }

    /** The site has no encrypted connection. Then you decide. */
    private fun plain(t: Tab) {
        val url = t.tried
        t.tried = ""
        if (url.isEmpty() || isFinishing || t !== tab) return
        AlertDialog.Builder(this).setTitle("No encrypted connection").setMessage("${short(url)} does not offer an encrypted connection. Others in your network can read and change what you see there.")
            .setNegativeButton("Go back", null).setPositiveButton("Open it anyway") { _, _ -> insecure.add(Uri.parse(url).host ?: ""); load(url) }.show()
    }

    /** Keeps your pages out of the overview of open apps, if you use a password or a private tab. */
    private fun hide() {
        val on = Lock.after >= 0 || ::tab.isInitialized && tab.secret
        if (android.os.Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(!on)
        else if (on) window.addFlags(WindowManager.LayoutParams.FLAG_SECURE) else window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }

    /** Without the VPN that you asked for, no page may stay alive: even a stopped page can load something again. */
    fun applyNetwork() = runOnUiThread {
        val ok = Engine.browserAllowed && Shelf.ready
        blocked.text = if (Engine.browserAllowed) "One moment" else "Connect your VPN first.\n\nYou told Haul to use only your VPN or Tor, and this browser would use your normal connection."
        tabs.forEach { it.web.settings.safeBrowsingEnabled = !Engine.needVpn }
        ServiceWorkerController.getInstance().serviceWorkerWebSettings.blockNetworkLoads = !ok
        if (privatePossible && PRIVATE in ProfileStore.getInstance().allProfileNames) ProfileStore.getInstance().getProfile(PRIVATE)?.serviceWorkerController?.serviceWorkerWebSettings?.blockNetworkLoads = !ok
        if (!ok && !shut) {
            sleep()
            endSheet()
            endWords(false)
            seek.visibility = View.GONE
            shut = true
            endFull()
            holder.removeAllViews()
            tabs.forEach { it.web.destroy() }
            tabs.clear()
            forgetPrivate()
            progress.part = 100
            popup?.dismiss()
            uncover()
            grab.visibility = View.GONE
            address.setText("")
        } else if (ok && shut) {
            shut = false
            wake()
            start()
            if (wish == null) paint()
        }
        blocked.visibility = if (ok) View.GONE else View.VISIBLE
    }

    private fun paint() {
        if (!::tab.isInitialized || shut) return
        if (!address.hasFocus()) address.setText(short(tab.url))
        count.text = tabs.size.toString()
        val start = tab.url.isEmpty()
        siteButton.setImageResource(if (tab.secret) R.drawable.ic_private else if (start) R.drawable.ic_find else if (tab.url.startsWith("https")) R.drawable.ic_lock else R.drawable.ic_open_lock)
        siteButton.contentDescription = if (start) "Search" else "About this page"
        homeButton.setImageResource(if (signin.isNotEmpty()) R.drawable.ic_close else R.drawable.ic_home)
        homeButton.contentDescription = if (signin.isNotEmpty()) "Cancel" else "Home"
        val known = KNOWN.containsMatchIn(Uri.parse(tab.url).host ?: "")
        val n = synchronized(tab.found) { tab.found.size }
        grab.text = if (signin.isNotEmpty()) "I am signed in" else "Download"
        grab.visibility = if (sheet == null && !address.hasFocus() && (signin.isNotEmpty() || n > 0 || known || tab.type.isNotEmpty())) View.VISIBLE else View.GONE
    }

    private fun note(t: Tab, u: Uri, kind: String, ref: String) {
        if (isPiece(u) || u.toString().length >= 6000) return
        val key = "${u.scheme}://${u.authority}${u.path}"
        synchronized(t.found) { if (t.found.size < 60 && key !in t.found) t.found[key] = Found(u.toString(), kind, ref) }
        holder.post { if (t === tab) paint() }
    }

    private fun askPage(t: Tab, then: () -> Unit = {}) {
        if (shut || t !in tabs) return
        val page = t.url
        t.web.evaluateJavascript(ASK) { answer ->
            if (t.url == page && t in tabs) try {
                val all = JSONArray(JSONArray("[$answer]").getString(0))
                for (i in 0 until all.length()) {
                    if (all.getJSONArray(i).getString(0) == "t") { t.type = all.getJSONArray(i).getString(1).take(60); if (t === tab) paint(); continue }
                    val u = Uri.parse(all.getJSONArray(i).getString(1))
                    val kind = kindOf(u) ?: if (all.getJSONArray(i).getString(0) == "m") "video" else continue
                    note(t, u, kind, page)
                }
            } catch (_: Exception) {}
            then()
        }
    }

    private inner class Client(val t: Tab) : WebViewClient() {
        private val empty get() = WebResourceResponse("text/plain", "utf-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0)))

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            val u = request.url
            if (u.scheme != "http" && u.scheme != "https") return null
            if (!Engine.mayLoad()) return empty
            // Emptied here and not only when the page "starts": Android reports that late, after the first videos.
            if (request.isForMainFrame) {
                synchronized(t.found) { t.found.clear() }
                t.emptied = true
            }
            if (blockAds && !request.isForMainFrame && isAd(u.host ?: "")) return empty
            val kind = kindOf(u)
            val streamed = request.requestHeaders.keys.any { it.equals("Range", true) }
            if (!request.isForMainFrame && (kind != null || streamed))
                note(t, u, kind ?: "video", request.requestHeaders.entries.firstOrNull { it.key.equals("Referer", true) }?.value ?: t.url)
            return null
        }

        private fun isAd(host: String): Boolean {
            var h = host.lowercase()
            while ('.' in h) {
                if (h in ads) return true
                h = h.substringAfter('.')
            }
            return false
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val u = request.url
            if (u.scheme == "http" || u.scheme == "https") {
                val better = if (request.isForMainFrame) upgrade(u.toString()) else null
                if (better == null) return false
                if (t.tried == u.toString()) { view.stopLoading(); plain(t) }  // the site sends you back to the open connection
                else { t.tried = u.toString(); view.loadUrl(better); patience(t) }
                return true
            }
            if (u.scheme == "haul") {  // only the start page has such links
                if (t.url.isEmpty() && t === tab) if (u.schemeSpecificPart == "downloads") leave() else {
                    address.requestFocus()
                    getSystemService(InputMethodManager::class.java).showSoftInput(address, 0)
                }
            } else if (u.scheme == "magnet") choose(JSONObject().put("page", true).put("url", u.toString()))
            else if (request.hasGesture()) say("This link wants to open another app. Haul stays here.")
            return true
        }

        override fun onPageStarted(view: WebView, url: String, icon: Bitmap?) {
            if (!url.startsWith("http")) return
            if (!t.emptied) synchronized(t.found) { t.found.clear() }
            t.icon = null
            view.setBackgroundColor(Color.WHITE)
            t.emptied = false
            t.type = ""
            t.url = url
            if (translated === t) { translator?.js("trGone()"); translated = null; hideWords() }
            if (t === tab) paint()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, reload: Boolean) {
            if (!url.startsWith("http")) return
            t.url = url  // also when a page changes its address without loading, like YouTube
            if (t === tab) paint()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) { if (request.isForMainFrame && t.tried.isNotEmpty()) plain(t) }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            if (t.tried.isNotEmpty()) plain(t)
            else if (t === tab && error.url == t.url && !isFinishing) AlertDialog.Builder(this@BrowserActivity).setTitle("This connection is not safe")
                .setMessage("${short(t.url)} could not prove who it is. Someone may be between you and the site, so Haul does not open it.").setPositiveButton("Close", null).show()
        }

        override fun onPageFinished(view: WebView, url: String) {
            if (url.startsWith("http")) {
                if (t.url == url && view.progress == 100) t.tried = ""
                if (!t.secret && !Lock.forget) Shelf.visit(view.title ?: "", url)
                foreign(t)
                askPage(t)
                view.postDelayed({ askPage(t) }, 2000)
            }
            if (signin.isNotEmpty()) CookieManager.getInstance().flush()
        }

        override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
            val url = t.url
            close(t)
            if (url.isNotEmpty()) say("This page needed too much memory: ${short(url)}")
            return true
        }
    }

    private inner class Chrome(val t: Tab) : WebChromeClient() {
        override fun onProgressChanged(view: WebView, n: Int) {
            if (t !== tab) return
            progress.part = if (t.url.isEmpty()) 100 else n
        }
        override fun onReceivedTitle(view: WebView, title: String?) { if (t.url.isNotEmpty()) t.title = title ?: "" }
        override fun onReceivedIcon(view: WebView, icon: Bitmap?) { if (t.url.isNotEmpty()) t.icon = icon }
        override fun onPermissionRequest(request: PermissionRequest) = request.deny()  // no camera, no microphone
        override fun onCreateWindow(view: WebView, dialog: Boolean, gesture: Boolean, result: Message): Boolean {
            // Haul's own code in a page may count as a tap there. Only a real one may open a window.
            if (!gesture || SystemClock.uptimeMillis() - touched > 4000) return false
            val fresh = make(t.secret)
            tabs.add(fresh)
            (result.obj as WebView.WebViewTransport).webView = fresh.web
            result.sendToTarget()
            show(fresh)
            return true
        }
        override fun onCloseWindow(window: WebView) { tabs.firstOrNull { it.web === window }?.let { close(it) } }
        override fun onShowFileChooser(view: WebView, back: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            upload?.onReceiveValue(null)
            upload = back
            return try { startActivityForResult(params.createIntent(), UPLOAD); true } catch (_: Exception) { upload = null; false }
        }
        override fun onShowCustomView(view: View, callback: CustomViewCallback) {
            if (full != null) return callback.onCustomViewHidden()
            full = view
            fullEnd = callback
            view.setBackgroundColor(Color.BLACK)
            (window.decorView as FrameLayout).addView(view, MATCH_PARENT, MATCH_PARENT)
            bars(false)
        }
        override fun onHideCustomView() = endFull()
    }

    private fun endFull() {
        val v = full ?: return
        (window.decorView as FrameLayout).removeView(v)
        full = null
        fullEnd?.onCustomViewHidden()
        bars(true)
    }

    private fun bars(on: Boolean) {
        if (android.os.Build.VERSION.SDK_INT >= 30) window.insetsController?.let {
            if (on) it.show(WindowInsets.Type.systemBars()) else {
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                it.hide(WindowInsets.Type.systemBars())
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = if (on) { dress(); window.decorView.systemUiVisibility and (View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY).inv() } else View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
        }
    }

    // downloading

    /** The one video, sound, picture or file that you see now. The sheet decides, with everything the page has loaded. */
    private fun watching() {
        val t = tab
        if (shut || t.url.isEmpty()) return
        askPage(t) { t.pages.look { frames ->
            if (isFinishing || t !== tab) return@look
            val all = frames.mapNotNull { try { JSONObject(it) } catch (_: Exception) { null } }
            val found = synchronized(t.found) { t.found.values.toList() }.map { f -> JSONObject().put("url", f.url).put("ref", if (f.ref.startsWith("http")) f.ref else t.url)
                .put("kind", if (f.kind == "m3u8" || f.kind == "mpd") f.kind else "file").put("sound", f.kind in setOf("mp3", "m4a", "flac", "ogg")).put("size", 0) }
            fun go() { if (!isFinishing && t === tab) choose(JSONObject().put("look", true).put("url", t.url).put("title", t.web.title ?: "").put("agent", t.web.settings.userAgentString)
                .put("frames", JSONArray(all)).put("found", JSONArray(found))) }
            val media = all.firstOrNull { it.optBoolean("top") }?.optJSONObject("media")
            val rect = media?.optJSONArray("rect")
            if (media == null || rect == null || media.optString("shot").isNotEmpty() || media.optBoolean("sound") || media.optInt("area") < 9000) return@look go()
            // The site does not let itself be copied, so this is a small piece of what is on your screen.
            val k = t.web.width / (all.first { it.optBoolean("top") }.optJSONArray("view")?.optDouble(0) ?: 400.0).coerceAtLeast(1.0)
            val box = android.graphics.Rect((rect.optDouble(0) * k).toInt(), (rect.optDouble(1) * k).toInt(), ((rect.optDouble(0) + rect.optDouble(2)) * k).toInt(), ((rect.optDouble(1) + rect.optDouble(3)) * k).toInt())
            photo(t, box, 320) { if (it.isNotEmpty()) media.put("shot", it); go() }
        } }
    }

    /** A picture of the page as you see it now, or of a part of it. */
    private fun photo(t: Tab, part: android.graphics.Rect?, wide: Int, then: (String) -> Unit) {
        val w = t.web
        val at = IntArray(2).also { w.getLocationInWindow(it) }
        val r = android.graphics.Rect(part ?: android.graphics.Rect(0, 0, w.width, w.height))
        if (!r.intersect(0, 0, w.width, w.height) || r.width() < 40 || r.height() < 30 || w.parent == null) return then("")
        val size = if (wide > 0) wide else r.width()
        try {
            r.offset(at[0], at[1])
            val b = Bitmap.createBitmap(size, maxOf(1, size * r.height() / r.width()), Bitmap.Config.ARGB_8888)
            android.view.PixelCopy.request(window, r, b, { ok ->
                val out = ByteArrayOutputStream()
                val dark = ok != android.view.PixelCopy.SUCCESS || wide > 0 && (0 until b.width step 9).all { x -> (0 until b.height step 9).all { y -> b.getPixel(x, y).let { maxOf(Color.red(it), Color.green(it), Color.blue(it)) < 25 } } }
                if (!dark) b.compress(Bitmap.CompressFormat.JPEG, if (wide > 0) 75 else 90, out)
                then(if (dark) "" else "data:image/jpeg;base64," + Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP))
            }, w.handler ?: return then(""))
        } catch (_: IllegalArgumentException) { then("") } catch (_: OutOfMemoryError) { then("") }
    }

    /** A file that exists only inside the page. */
    private fun made(t: Tab, url: String, name: String) {
        fun save(data: String, name: String) = thread {
            val done = try {
                val raw = if (data.substringBefore(',').endsWith(";base64")) Base64.decode(data.substringAfter(','), Base64.DEFAULT) else Uri.decode(data.substringAfter(',')).toByteArray()
                Engine.post("/api/made", raw, mapOf("X-Name" to Uri.encode(name.take(150)))) ?: JSONObject().put("error", "Haul does not answer. Try again.")
            } catch (_: IllegalArgumentException) { JSONObject().put("error", "This file could not be read.") }
            runOnUiThread { say(done.optString("error").ifEmpty { "Saved: ${done.optString("name")}" }) }
        }
        val title = name.substringBeforeLast('.').let { if (Regex("[0-9a-f-]{30,}").matches(it)) "File from ${short(t.url)}." + name.substringAfterLast('.') else name }
        AlertDialog.Builder(this).setTitle("Save this file?").setMessage("$title\n\n${short(t.url)} has made this file itself.").setNegativeButton("Cancel", null).setPositiveButton("Save") { _, _ ->
            if (url.startsWith("data:")) save(url, title) else t.pages.file(url) { m -> if (m?.has("data") == true) save(m.getString("data"), m.optString("name").ifEmpty { title }) else say(if (m?.has("big") == true) "This file is too large to take it out of the page." else "The page did not hand out this file.") }
        }.show()
    }

    // translating

    private val mine get() = Engine.prefs().getString("tr_to", "").orEmpty().ifEmpty { Locale.getDefault().language.ifEmpty { "en" } }
    private val always get() = Engine.prefs().getStringSet("tr_always", emptySet())!!
    private fun tongue(code: String) = Locale.forLanguageTag(code).getDisplayName(Locale.ENGLISH).ifEmpty { code }

    /** Offers the translation of a page in another language, or starts it if you wished so. */
    private fun foreign(t: Tab) {
        if (shut || translated === t) return
        t.web.evaluateJavascript("(document.documentElement.lang || document.querySelector('meta[http-equiv=\"content-language\" i]')?.content || '')") { a ->
            val code = a.trim('"').lowercase().substringBefore('-').substringBefore('_').filter { it in 'a'..'z' }
            if (t !in tabs || t !== tab || translated === t || code.length !in 2..3) return@evaluateJavascript
            val again = t.goal
            if (again.isNotEmpty() && code != again) translate(t, again)
            else if (code != mine && code in always) translate(t)
            else if (code != mine && code !in notNow && signin.isEmpty() && code == Locale.forLanguageTag(code).language && tongue(code) != code) { words = JSONObject().put("state", "offer").put("from", code); showWords() }
        }
    }

    private fun translate(t: Tab, to: String = mine, from: String = "") {
        if (shut || t.url.isEmpty()) return
        translator?.let { if (it.round != Engine.round) { it.end(); translator = null } }
        translated = t
        t.goal = to
        words = JSONObject().put("state", "looking")
        val tr = translator ?: Translator(this, { translated?.pages }, { back -> translated?.let { photo(it, null, 0, back) } ?: back("") }) { m -> heard(m) }.also { translator = it }
        tr.start(to, from)
        showWords()
    }

    private fun heard(m: JSONObject) {
        if (m.optBoolean("gone")) { translator?.end(); translator = null }
        when (m.optString("state")) {
            "languages" -> languages = m
            "off" -> {}
            else -> if (translated != null) {
                words = m
                if (m.optString("state") == "on" && languages == null) translator?.js("trLanguages()")
                if (m.optString("note").isNotEmpty()) say(m.optString("note"))
                showWords()
            }
        }
    }

    private fun hideWords() { words = JSONObject(); strip.visibility = View.GONE }

    private fun endWords(back: Boolean = true) {
        translator?.js("trGone()")
        translated?.let { t ->
            t.goal = ""
            if (back) { t.pages.run("window.__haulTr && __haulTr.stop()") {}; t.pages.words("stop", JSONArray()) {} }
        }
        translated = null
        // The languages need much memory. If you go on translating, they are there again within a second.
        translator?.let { old -> translator = null; old.end() }
        hideWords()
    }

    private fun showWords() {
        if (!::strip.isInitialized) return
        val state = words.optString("state")
        if (state.isEmpty() || ::tab.isInitialized && translated != null && translated !== tab) { strip.visibility = View.GONE; return }
        if (state == "offer" && translated != null) return
        val from = words.optString("from")
        val mb = { k: String -> Math.round(words.optDouble(k, 0.0) / 1e6) }
        stripText.text = when (state) {
            "offer" -> "This page is in ${tongue(from)}"
            "loading" -> if (words.optDouble("total", 0.0) > 0) "Loading ${tongue(from)}, ${mb("done")} of ${mb("total")} MB" else "Starting the translator"
            "on" -> "${tongue(from)} to ${tongue(words.optString("to"))}"
            "reading" -> words.optString("text")
            "unknown" -> "Which language is this?"
            "same" -> "This page is already in ${tongue(words.optString("to"))}"
            "error" -> words.optString("error")
            else -> "Looking at the language"
        }
        stripText.isSingleLine = state != "error"
        stripDo.text = when (state) { "offer" -> "Translate"; "on" -> "Options"; "unknown", "same" -> "Choose"; "error" -> "Try again"; else -> "" }
        stripDo.visibility = if (stripDo.text.isEmpty()) View.GONE else View.VISIBLE
        stripDo.setOnClickListener {
            when (state) {
                "offer" -> translate(tab)
                "on" -> options()
                "unknown", "same" -> language("The page is in", false)
                "error" -> translated?.let { translate(it, it.goal) }
            }
        }
        strip.visibility = View.VISIBLE
    }

    private fun options() {
        val from = words.optString("from")
        val list = mutableListOf<Pair<String, () -> Unit>>("Translate the text in pictures" to { translator?.js("trPictures()"); Unit })
        if (words.optInt("tracks") > 0) list.add("Translate the subtitles" to { translator?.js("trSubtitles()"); Unit })
        list.add("Into another language" to { language("Translate into", true) })
        list.add("The page is in another language" to { language("The page is in", false) })
        list.add((if (from in always) "Do not always translate ${tongue(from)}" else "Always translate ${tongue(from)}") to {
            Engine.prefs().edit().putStringSet("tr_always", if (from in always) always - from else always + from).apply()
        })
        list.add("Show the original" to { endWords() })
        AlertDialog.Builder(this).setTitle("Translation").setItems(list.map { it.first }.toTypedArray()) { _, i -> list[i].second() }.show()
    }

    private fun language(title: String, to: Boolean) {
        val t = translated ?: return
        val some = languages?.optJSONArray(if (to) "to" else "from")?.let { a -> (0 until a.length()).map { a.getString(it) } } ?: listOf("de", "en", "fr", "es", "it", "pt", "nl", "pl", "tr", "ru", "uk", "ar", "hi", "ja", "ko", "zh")
        val sorted = some.sortedBy { tongue(it) }
        AlertDialog.Builder(this).setTitle(title).setItems(sorted.map { tongue(it) }.toTypedArray()) { _, i ->
            if (to) { Engine.prefs().edit().putString("tr_to", sorted[i]).apply(); translate(t, sorted[i], words.optString("from")) } else translate(t, t.goal.ifEmpty { mine }, sorted[i])
        }.show()
    }

    /** The sign-in for exactly this address, so that a video for members can be loaded. */
    private fun cookies(url: String, own: CookieManager? = if (tab.secret) jar(tab) else null): JSONArray {
        val u = Uri.parse(url)
        val mine = if (own != null) own.getCookie(url).orEmpty().split("; ").filter { '=' in it }.associate { it.substringBefore('=') to it.substringAfter('=') } else Cookies.of(url)
        return JSONArray(mine.map { (k, v) ->
            JSONObject().put("name", k).put("value", v).put("domain", u.host ?: "").put("path", "/").put("secure", u.scheme == "https")
        })
    }

    private fun file(t: Tab, url: String, agent: String, disposition: String?, type: String?, length: Long) {
        if (url.startsWith("blob:") || url.startsWith("data:")) return made(t, url, URLUtil.guessFileName("https://x/" + (if (url.startsWith("data:")) "" else url.substringAfterLast('/')), disposition, type))
        if (!url.startsWith("http")) return say("Haul can't load this kind of link.")
        choose(JSONObject().put("file", true).put("url", url).put("ref", t.url.ifEmpty { url }).put("title", URLUtil.guessFileName(url, disposition, type))
            .put("size", length).put("type", type ?: "").put("agent", agent).put("cookies", cookies(url)))
        if (t.web.copyBackForwardList().size == 0 && tabs.size > 1) close(t)  // a tab that was only opened for the file
    }

    private fun choose(m: JSONObject) {
        val url = m.getString("url")
        if ((m.optBoolean("page") || m.optBoolean("look")) && !url.startsWith("magnet:")) {
            if (tab.secret) { if (!m.optBoolean("look")) m.put("cookies", cookies(url)) }
            // Haul may use your sign-in for a site only after you picked something there.
            else if (Cookies.of(url).keys.any { it in setOf("sessionid", "c_user", "auth_token", "reddit_session", "LOGIN_INFO", "_pinterest_sess", "dailymotion_auth") }) Cookies.use(Cookies.siteOf(url))
        }
        openSheet(m)
    }

    /** The same choices as in Haul itself, with every version of the video, while the page stays open behind them. */
    @SuppressLint("SetJavaScriptEnabled")
    private fun openSheet(m: JSONObject) {
        if (shut) return
        endSheet()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(address.windowToken, 0)
        val home = "http://127.0.0.1:${Engine.port}/"
        val w = WebView(this).apply {
            setBackgroundColor(getColor(R.color.ground))
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                allowFileAccess = false
                allowContentAccess = false
                cacheMode = WebSettings.LOAD_NO_CACHE
                textZoom = (100 * resources.configuration.fontScale).toInt().coerceAtMost(130)
            }
            addJavascriptInterface(SheetBridge(), "HaulAndroid")
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = !request.url.toString().startsWith(home)
                override fun onPageFinished(view: WebView, url: String) {
                    // The page looks at Haul's settings first; then it takes the choice.
                    view.evaluateJavascript("(function f(n) { window.haulReady ? haulGrab($m) : n && setTimeout(() => f(n - 1), 100) })(80)", null)
                }
                override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean { endSheet(); return true }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onJsConfirm(view: WebView, url: String, message: String, result: JsResult): Boolean { result.confirm(); return true }
            }
        }
        val head = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(20), dp(6), dp(6), 0)
            addView(TextView(this@BrowserActivity).apply { text = "Download"; textSize = 19f; typeface = Typeface.DEFAULT_BOLD; setTextColor(getColor(R.color.ink)) }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(ImageButton(this@BrowserActivity).apply {
                setImageResource(R.drawable.ic_close)
                imageTintList = ColorStateList.valueOf(getColor(R.color.ink))
                contentDescription = "Close the choices"
                background = RippleDrawable(ColorStateList.valueOf(0x33888888), null, null)
                setOnClickListener { endSheet() }
            }, dp(48), dp(48))
        }
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            isClickable = true
            background = GradientDrawable().apply { setColor(getColor(R.color.ground)); val r = dp(18).toFloat(); cornerRadii = floatArrayOf(r, r, r, r, 0f, 0f, 0f, 0f) }
            clipToOutline = true
            elevation = dp(12).toFloat()
            addView(head, MATCH_PARENT, WRAP_CONTENT)
            addView(w, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        }
        sheetWeb = w
        sheet = FrameLayout(this).apply {
            setBackgroundColor(0x8C08162A.toInt())
            setOnClickListener { endSheet() }
            addView(card, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT).apply { topMargin = dp(64) })
        }
        body.addView(sheet, MATCH_PARENT, MATCH_PARENT)
        w.loadUrl("$home?phone&sheet#key=${Engine.key}")
        paint()
    }

    private fun endSheet() {
        val old = sheet ?: return
        body.removeView(old)
        sheet = null
        (sheetWeb?.parent as? LinearLayout)?.removeView(sheetWeb)
        sheetWeb?.destroy()
        sheetWeb = null
        paint()
    }

    private inner class SheetBridge {
        private val jar = jar(tab)
        private val secret = tab.secret
        /** The sign-in for one address that the page itself has loaded. */
        @JavascriptInterface fun cookies(url: String): String = if (url.startsWith("http")) cookies(url, if (secret) jar else null).toString() else "[]"
        @JavascriptInterface fun post(text: String) {
            val m = JSONObject(text)
            runOnUiThread {
                if (sheet == null || Uri.parse(sheetWeb?.url ?: "").let { it.host != "127.0.0.1" || it.port != Engine.port }) return@runOnUiThread
                when (m.getString("action")) {
                    "sheet" -> {
                        endSheet()
                        if (m.optBoolean("added")) {
                            say("Added to your downloads")
                            try { DownloadService.start(this@BrowserActivity) } catch (e: IllegalStateException) { android.util.Log.w("Haul", "service", e) }
                        }
                    }
                    "peek" -> {
                        val id = m.getString("id")
                        val url = m.getString("url")
                        val code = Peek.code(url)
                        val answer = { text: String? -> sheetWeb?.evaluateJavascript("haulPeeked(${JSONObject.quote(id)}, ${if (text == null) "null" else JSONObject.quote(text)})", null); Unit }
                        // Usually the post is already open right here. A private tab is never opened a second time elsewhere.
                        if (code == null) answer(null) else Peek.read(tab.web, code) { if (it != null || tab.secret) answer(it) else Peek.open(this@BrowserActivity, url, answer) }
                    }
                    "signin" -> { endSheet(); signin = m.getString("site"); open("https://www.$signin/"); paint() }
                }
            }
        }
        @JavascriptInterface fun clipboard() = ""
    }

    private fun back(signed: Boolean) {
        setResult(RESULT_OK, Intent().putExtra("signed", signed))
        finish()
    }

    private fun leave() {
        if (sheet != null) return endSheet()
        if (signin.isEmpty() || shut) return leaveQuietly()
        CookieManager.getInstance().flush()
        Cookies.use(signin)
        back(true)
    }

    private fun pressed(w: WebView): Boolean {
        val hit = w.hitTestResult
        val link = hit.extra ?: return false
        val picture = hit.type == WebView.HitTestResult.IMAGE_TYPE || hit.type == WebView.HitTestResult.SRC_IMAGE_ANCHOR_TYPE
        if (!picture && hit.type != WebView.HitTestResult.SRC_ANCHOR_TYPE || !link.startsWith("http")) return false
        AlertDialog.Builder(this).setTitle(link.take(120)).setItems(arrayOf(if (picture) "Download picture" else "Download", "Open in new tab", "Copy link")) { _, i ->
            when (i) {
                0 -> if (picture) file(tab, link, w.settings.userAgentString, null, null, -1) else choose(JSONObject().put("page", true).put("url", link))
                1 -> open(link, tab.secret)
                2 -> copy(link)
            }
        }.show()
        return true
    }

    // menu, bookmarks, history

    private fun menu() {
        if (shut) return
        val k = skin
        val here = tab.url.isNotEmpty()
        val marked = here && pagesOf("marks").any { it.second == tab.url }
        lateinit var box: PopupWindow
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(0, dp(10), 0, dp(10)) }
        fun button(icon: Int, name: String, on: Boolean, full: Boolean = false, then: () -> Unit) = FrameLayout(this).apply {
            addView(image(icon, if (full) (if (k.dark) 0xFF1D1B2E.toInt() else Color.WHITE) else k.ink, name) { box.dismiss(); then() }.apply {
                background = touch(shape(if (full) k.accent else k.top, if (full) 14 else 23))
                isEnabled = on
                alpha = if (on) 1f else 0.35f
            }, FrameLayout.LayoutParams(dp(46), dp(46), Gravity.CENTER))
        }
        list.addView(LinearLayout(this).apply {
            setPadding(dp(8), 0, dp(8), dp(8))
            for (b in listOf(button(R.drawable.ic_forward, "Forward", tab.web.canGoForward()) { tab.web.goForward() },
                button(if (marked) R.drawable.ic_star_full else R.drawable.ic_star, if (marked) "Remove bookmark" else "Add bookmark", here, marked) {
                    Shelf.mark(tab.title.ifBlank { short(tab.url) }, tab.url, !marked)
                    say(if (marked) "Bookmark removed" else "Bookmark added")
                },
                button(R.drawable.ic_down, "Download from this page", here) { watching() },
                button(R.drawable.ic_info, "About this page", here) { about() },
                button(R.drawable.ic_reload, "Load again", here) { tab.web.reload() })) addView(b, LinearLayout.LayoutParams(0, dp(50), 1f))
        }, MATCH_PARENT, WRAP_CONTENT)
        fun item(icon: Int, words: String, ticked: Boolean? = null, then: () -> Unit) = list.addView(LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            background = touch(null, 1)
            setPadding(dp(20), 0, dp(14), 0)
            addView(ImageView(this@BrowserActivity).apply { setImageResource(icon); imageTintList = ColorStateList.valueOf(k.soft) }, dp(22), dp(22))
            addView(text(words, 16f, k.ink), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginStart = dp(18) })
            if (ticked != null) addView(CheckBox(this@BrowserActivity).apply { isChecked = ticked; isClickable = false; isFocusable = false; buttonTintList = ColorStateList.valueOf(if (ticked) k.accent else k.soft) })
            setOnClickListener { box.dismiss(); then() }
        }, MATCH_PARENT, dp(48))
        fun gap() = list.addView(View(this).apply { setBackgroundColor(k.line) }, LinearLayout.LayoutParams(MATCH_PARENT, maxOf(1, dp(1))).apply { setMargins(dp(20), dp(6), dp(20), dp(6)) })
        item(R.drawable.ic_plus, "New tab") { open(null) }
        item(R.drawable.ic_private, "New private tab") { openPrivate() }
        gap()
        item(R.drawable.ic_history, "History") { openHistory() }
        item(R.drawable.ic_trash, "Delete browser data") { clear() }
        gap()
        item(R.drawable.ic_down, "Downloads") { leave() }
        item(R.drawable.ic_bookmarks, "Bookmarks") { showPages("marks", "Bookmarks") }
        gap()
        if (here) {
            item(R.drawable.ic_words, "Translate this page") { translate(tab) }
            item(R.drawable.ic_find, "Find in this page") {
                seek.visibility = View.VISIBLE
                findField.requestFocus()
                getSystemService(InputMethodManager::class.java).showSoftInput(findField, 0)
            }
            item(R.drawable.ic_share, "Share") { startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, tab.url), null)) }
            item(R.drawable.ic_computer, "Computer version", tab.desktop) { desktop() }
        }
        item(R.drawable.ic_shield, "Block ads and trackers", blockAds) {
            blockAds = !blockAds
            Engine.prefs().edit().putBoolean("block_ads", blockAds).apply()
            if (here) tab.web.reload()
        }
        val low = Engine.prefs().getBoolean("bar_low", false)
        item(R.drawable.ic_place, "Address bar at the bottom", low) { Engine.prefs().edit().putBoolean("bar_low", !low).apply(); arrange(); dress() }
        item(R.drawable.ic_find, "Search with ${engine()}") {
            val names = ENGINES.keys.toTypedArray()
            AlertDialog.Builder(this).setTitle("Search with").setSingleChoiceItems(names, names.indexOf(engine())) { d, i -> Engine.prefs().edit().putString("search", names[i]).apply(); d.dismiss() }.show()
        }
        box = PopupWindow(ScrollView(this).apply { isVerticalScrollBarEnabled = false; addView(list); background = shape(k.card, 24); clipToOutline = true }, dp(292), WRAP_CONTENT, true)
        box.setBackgroundDrawable(shape(k.card, 24))
        box.elevation = dp(10).toFloat()
        box.setOnDismissListener { popup = null }
        popup = box
        val space = IntArray(2).also { bar.getLocationInWindow(it) }
        if (low) box.showAtLocation(root, Gravity.BOTTOM or Gravity.END, dp(6), window.decorView.height - space[1] - bar.height + dp(6)) else box.showAtLocation(root, Gravity.TOP or Gravity.END, dp(6), space[1] + dp(4))
    }

    private fun engine() = Engine.prefs().getString("search", "").let { if (it in ENGINES) it!! else ENGINES.keys.first() }

    private fun about() {
        val url = tab.url
        val safe = url.startsWith("https")
        val names = jar(tab).getCookie(url).orEmpty().split("; ").filter { '=' in it }.map { it.substringBefore('=') }
        AlertDialog.Builder(this).setTitle(short(url)).setMessage((if (safe) "The connection is encrypted. Nobody on the way can read along." else "The connection is not encrypted. Others in your network can read along.") +
            "\n\n" + (if (names.isEmpty()) "This site has stored no cookies." else "Cookies of this site: ${names.size}. They also keep you signed in.") + "\n\n" + (if (blockAds) "Ads and trackers are blocked." else "Ads and trackers are allowed.") + "\n\n" + url.take(300))
            .setPositiveButton("Close", null).setNeutralButton("Copy address") { _, _ -> copy(url) }.apply {
                if (names.isNotEmpty()) setNegativeButton("Delete cookies") { _, _ ->
                    val host = Uri.parse(url).host ?: ""
                    for (n in names) for (d in listOf("", "; Domain=$host", "; Domain=.${Cookies.siteOf(url)}")) jar(tab).setCookie(url, "$n=; Max-Age=0; Path=/$d" + if (safe) "; Secure" else "")
                    jar(tab).flush()
                    tab.web.reload()
                }
            }.show()
    }

    private fun desktop() {
        val s = tab.web.settings
        tab.desktop = !tab.desktop
        s.userAgentString = if (tab.desktop) s.userAgentString.replace(Regex("""\(Linux; Android [^)]*\)"""), "(X11; Linux x86_64)").replace(" Mobile ", " ") else
            WebSettings.getDefaultUserAgent(this).replace("; wv", "").replace(Regex("""Version/[\d.]+ """), "")
        tab.web.reload()
    }

    private fun pagesOf(where: String) = (if (where == "history") Shelf.history else Shelf.marks).map { it.title to it.url }

    /** The history can have a password of its own. It closes again as soon as you leave it. */
    private fun openHistory() {
        if (!Shelf.locked) return showPages("history", "History")
        val field = EditText(this).apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD; hint = "Password of the history"; imeOptions = EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING }
        val box = FrameLayout(this).apply { setPadding(dp(22), dp(8), dp(22), 0); addView(field) }
        AlertDialog.Builder(this).setTitle("History is locked").setView(box).setNegativeButton("Cancel", null).setPositiveButton("Open") { _, _ ->
            val given = field.text.toString()
            field.setText("")
            thread { val wrong = Shelf.unlock(given); runOnUiThread { if (!isFinishing) if (wrong == null) showPages("history", "History") else { say(wrong); openHistory() } } }
        }.show()
        field.requestFocus()
    }

    private fun showPages(where: String, title: String, only: String = "") {
        val k = skin
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(0, 0, 0, dp(24)) }
        fun fill(words: String) {
            list.removeAllViews()
            val some = pagesOf(where).filter { words.isBlank() || (it.first + it.second).contains(words.trim(), true) }
            for ((name, url) in some.take(200)) list.addView(line(name, url, k).apply {
                background = touch(null, 1)
                setOnClickListener { uncover(); load(url) }
                addView(image(R.drawable.ic_close, k.soft, "Delete $name") { if (where == "history") Shelf.drop(url) else Shelf.mark(name, url, false); list.removeView(this) }, dp(46), dp(46))
            }, MATCH_PARENT, WRAP_CONTENT)
            if (some.isEmpty()) list.addView(TextView(this).apply {
                text = if (words.isNotBlank()) "Nothing found." else if (where == "history") "Nothing here yet." else "Open a page, then tap the star in the menu."
                textSize = 16.5f
                gravity = Gravity.CENTER
                setTextColor(k.soft)
                setPadding(dp(40), dp(90), dp(40), 0)
            }, MATCH_PARENT, WRAP_CONTENT)
        }
        val field = EditText(this).apply {
            hint = "Search"
            textSize = 16.5f
            isSingleLine = true
            background = shape(k.pill, 23)
            setTextColor(k.ink)
            setHintTextColor(k.soft)
            setPadding(dp(20), 0, dp(20), 0)
            imeOptions = EditorInfo.IME_ACTION_SEARCH or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
                override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = fill(s.toString())
                override fun afterTextChanged(s: android.text.Editable?) {}
            })
        }
        fill(only)
        coverWith(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(k.top)
            addView(LinearLayout(this@BrowserActivity).apply {
                gravity = Gravity.CENTER_VERTICAL
                addView(image(R.drawable.ic_back, k.ink, "Back to the page") { uncover() }, dp(54), dp(60))
                addView(text(title, 21f, k.ink, true), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
                if (where == "history") addView(image(R.drawable.ic_trash, k.ink, "Delete browser data") { clear() }, dp(54), dp(60))
            }, MATCH_PARENT, dp(60))
            addView(field, LinearLayout.LayoutParams(MATCH_PARENT, dp(46)).apply { setMargins(dp(14), 0, dp(14), dp(10)) })
            addView(ScrollView(this@BrowserActivity).apply { addView(list) }, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
            tag = where
        })
    }

    private fun clear() {
        AlertDialog.Builder(this).setMessage("Delete history, cookies and saved pages? You are then signed out of every site. Bookmarks stay.").setNegativeButton("Cancel", null)
            .setPositiveButton("Delete") { _, _ ->
                uncover()
                Shelf.wipe()
                WebStorage.getInstance().deleteAllData()
                tabs.forEach { it.web.clearCache(true); it.web.clearHistory(); it.web.clearFormData() }
                Cookies.forget { say("Deleted") }
                tabs.toList().forEach { close(it) }
            }.show()
    }

    private fun copy(text: String) = getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Link", text))
    private fun say(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    // system

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        when {
            shut -> leaveQuietly()
            full != null -> endFull()
            cover != null -> uncover()
            sheet != null -> endSheet()
            address.hasFocus() -> { getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(address.windowToken, 0); address.clearFocus() }
            seek.visibility == View.VISIBLE -> endSeek()
            tab.web.canGoBack() -> tab.web.goBack()
            tabs.size > 1 -> close(tab)
            else -> leaveQuietly()
        }
    }

    private fun leaveQuietly() { signin = ""; back(false) }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(code: Int, result: Int, d: Intent?) {
        super.onActivityResult(code, result, d)
        if (code == UPLOAD) {
            upload?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, d))
            upload = null
        }
    }

    private var touched = 0L
    override fun dispatchTouchEvent(e: android.view.MotionEvent): Boolean { touched = SystemClock.uptimeMillis(); return super.dispatchTouchEvent(e) }
    override fun dispatchKeyEvent(e: android.view.KeyEvent): Boolean { touched = SystemClock.uptimeMillis(); return super.dispatchKeyEvent(e) }

    override fun onPause() { sleep(); Lock.paused(); if (!shut) tab.web.onPause(); super.onPause() }
    override fun onStop() { if (cover?.tag == "history") uncover(); super.onStop() }
    override fun onResume() {
        super.onResume()
        if (Lock.back()) return leaveQuietly()
        hide()
        if (!shut) tab.web.onResume()
        applyNetwork()
    }

    override fun onDestroy() {
        Engine.watchers.remove(watcher)
        if (current === this) current = null
        endFull()
        endSheet()
        endWords(false)
        tabs.forEach { holder.removeView(it.web); it.web.destroy() }
        tabs.clear()
        forgetPrivate()
        super.onDestroy()
    }
}
