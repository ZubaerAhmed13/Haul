package io.github.zubaerahmed13.haul

import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Message
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.ServiceWorkerController
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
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
import android.widget.PopupMenu
import android.widget.ProgressBar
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
        private const val NO_CALLS = "for (const k of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel']) try { Object.defineProperty(window, k, { value: undefined }) } catch {}"
        // What the page itself knows. Android plays a video that it still remembers without announcing it again.
        private const val ASK = "JSON.stringify([...document.querySelectorAll('video,audio')].map(m => ['m', m.currentSrc || m.src]).concat(performance.getEntriesByType('resource').map(r => ['r', r.name])).filter(x => /^https?:/.test(x[1]) && x[1].length < 6000).slice(-800))"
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
    private lateinit var progress: ProgressBar
    private lateinit var bar: LinearLayout
    private lateinit var blocked: TextView
    private var full: View? = null
    private var fullEnd: WebChromeClient.CustomViewCallback? = null
    private var upload: ValueCallback<Array<Uri>>? = null
    private var signin = ""
    private var shut = false
    private val ads by lazy { assets.open("ads.txt").bufferedReader().readLines().filter { it.isNotBlank() }.toHashSet() }
    @Volatile private var blockAds = true
    private val watcher: () -> Unit = { applyNetwork() }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        current = this
        blockAds = Engine.prefs().getBoolean("block_ads", true)
        forgetPrivate()  // in case Haul was closed the hard way
        address = AutoCompleteTextView(this).apply {
            hint = "Search or enter an address"
            setHintTextColor(0xFFB9CBE4.toInt())
            setTextColor(Color.WHITE)
            textSize = 16f
            isSingleLine = true
            ellipsize = TextUtils.TruncateAt.END
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            imeOptions = EditorInfo.IME_ACTION_GO or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            setSelectAllOnFocus(true)
            background = GradientDrawable().apply { setColor(0xFF24528C.toInt()); cornerRadius = dp(20).toFloat() }
            setPadding(dp(16), 0, dp(16), 0)
            setOnEditorActionListener { _, _, _ -> go(text.toString()); true }
            threshold = 1
            val hints = Hints()
            setAdapter(hints)
            setOnItemClickListener { _, _, i, _ -> hints.at(i)?.let { load(it) } }
            setOnFocusChangeListener { _, on -> if (!shut) setText(if (on) tab.url else short(tab.url)) }
        }
        count = TextView(this).apply {
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            textSize = 14f
            typeface = Typeface.DEFAULT_BOLD
            background = GradientDrawable().apply { setStroke(dp(2), Color.WHITE); cornerRadius = dp(6).toFloat() }
        }
        val countBox = FrameLayout(this).apply {
            addView(count, FrameLayout.LayoutParams(dp(24), dp(24), Gravity.CENTER))
            contentDescription = "Tabs"
            setOnClickListener { showTabs() }
        }
        bar = LinearLayout(this).apply {
            setBackgroundColor(getColor(R.color.bar))
            gravity = Gravity.CENTER_VERTICAL
            addView(round(R.drawable.ic_close, "Back to your downloads") { leave() }, dp(48), dp(56))
            addView(address, LinearLayout.LayoutParams(0, dp(40), 1f))
            addView(countBox, dp(48), dp(56))
            addView(round(R.drawable.ic_more, "More") { menu(it) }, dp(44), dp(56))
        }
        progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { progressTintList = ColorStateList.valueOf(getColor(R.color.buoy)); max = 100 }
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
            setOnClickListener { if (signin.isNotEmpty()) leave() else askPage(tab) { if (!isFinishing) showFound() } }
        }
        seek = LinearLayout(this).apply {
            setBackgroundColor(getColor(R.color.bar))
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            val field = EditText(this@BrowserActivity).apply {
                hint = "Find in this page"
                setHintTextColor(0xFFB9CBE4.toInt())
                setTextColor(Color.WHITE)
                textSize = 16f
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
            addView(field, LinearLayout.LayoutParams(0, dp(48), 1f).apply { marginStart = dp(12) })
            addView(small("Previous") { tab.web.findNext(false) })
            addView(small("Next") { tab.web.findNext(true) })
            addView(small("Close") { endSeek() })
        }
        body = FrameLayout(this).apply {
            addView(holder, MATCH_PARENT, MATCH_PARENT)
            addView(progress, FrameLayout.LayoutParams(MATCH_PARENT, dp(4), Gravity.TOP))
            addView(grab, FrameLayout.LayoutParams(WRAP_CONTENT, dp(56), Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, dp(18), dp(20)) })
            addView(blocked, MATCH_PARENT, MATCH_PARENT)
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(bar, MATCH_PARENT, WRAP_CONTENT)
            addView(seek, MATCH_PARENT, WRAP_CONTENT)
            addView(body, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        })
        Engine.watchers.add(watcher)
        shut = !Engine.browserAllowed
        if (!shut) wake()
        applyNetwork()
        start(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        start(intent)
    }

    private fun start(i: Intent?) {
        signin = i?.getStringExtra("signin") ?: ""
        if (shut) return
        if (signin.isNotEmpty()) open("https://www.$signin/") else i?.getStringExtra("url")?.let { load(it) }
        paint()
    }

    private fun round(icon: Int, name: String, then: (View) -> Unit) = ImageButton(this).apply {
        setImageResource(icon)
        contentDescription = name
        background = RippleDrawable(ColorStateList.valueOf(0x40FFFFFF), null, null)
        setOnClickListener(then)
    }

    private fun small(text: String, then: () -> Unit) = Button(this, null, android.R.attr.borderlessButtonStyle).apply {
        this.text = text
        isAllCaps = false
        minWidth = 0
        minimumWidth = 0
        setPadding(dp(10), 0, dp(10), 0)
        setTextColor(Color.WHITE)
        setOnClickListener { if (!shut) then() }
    }

    private fun endSeek() {
        seek.visibility = View.GONE
        if (!shut) tab.web.clearMatches()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(seek.windowToken, 0)
    }

    /** Pages you know, while you type an address. They never leave this phone. */
    private inner class Hints : ArrayAdapter<String>(this, android.R.layout.simple_list_item_2, android.R.id.text1) {
        private var shown = listOf<Pair<String, String>>()
        fun at(i: Int) = shown.getOrNull(i)?.second
        override fun getCount() = shown.size
        override fun getItem(i: Int) = shown.getOrNull(i)?.second
        override fun getView(i: Int, old: View?, parent: android.view.ViewGroup): View = super.getView(i, old, parent).apply {
            findViewById<TextView>(android.R.id.text1).run { text = shown.getOrNull(i)?.first; isSingleLine = true; textSize = 16f }
            findViewById<TextView>(android.R.id.text2).run { text = shown.getOrNull(i)?.second?.substringAfter("://"); isSingleLine = true }
        }
        override fun getFilter() = object : Filter() {
            override fun performFiltering(typed: CharSequence?): FilterResults {
                val words = typed.toString().lowercase().split(' ').filter { it.isNotEmpty() }
                val all = if (words.isEmpty()) listOf() else (pagesOf("bookmarks") + pagesOf("history")).distinctBy { it.second }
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
        val a = try { JSONArray(Engine.prefs().getString("tabs", "[]")) } catch (_: Exception) { JSONArray() }
        for (i in 0 until minOf(a.length(), 11)) a.getJSONObject(i).let { o ->
            tabs.add(make().apply { asleep = o.getString("url"); url = asleep; title = o.getString("title") })
        }
        if (tabs.isEmpty()) open(null) else show(tabs[Engine.prefs().getInt("tab", 0).coerceIn(tabs.indices)])
    }

    private fun sleep() {
        if (shut) return
        val real = tabs.filter { it.url.startsWith("http") && !it.secret }
        Engine.prefs().edit().putString("tabs", JSONArray(real.map { JSONObject().put("url", it.url).put("title", it.title) }).toString())
            .putInt("tab", maxOf(0, real.indexOf(tab))).apply()
    }

    private fun show(t: Tab) {
        if (::tab.isInitialized && tab !== t) { tab.web.onPause(); endSeek(); endSheet() }
        tab = t
        holder.removeAllViews()
        holder.addView(t.web, MATCH_PARENT, MATCH_PARENT)
        t.web.onResume()
        if (t.asleep.isNotEmpty()) t.asleep.let { t.asleep = ""; t.web.loadUrl(it) }
        paint()
    }

    private fun close(t: Tab) {
        val i = tabs.indexOf(t)
        tabs.remove(t)
        holder.removeView(t.web)
        t.web.destroy()
        if (t.secret && tabs.none { it.secret }) forgetPrivate()
        if (tabs.isEmpty()) open(null) else if (tab === t) show(tabs[maxOf(0, i - 1)]) else paint()
    }

    private fun showTabs() {
        if (shut) return
        endSheet()
        lateinit var box: AlertDialog
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(8), dp(8), 0) }
        for (t in tabs.toList()) list.addView(LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            background = RippleDrawable(ColorStateList.valueOf(0x22000000), GradientDrawable().apply { setColor(if (t === tab) getColor(R.color.ground) else Color.TRANSPARENT); cornerRadius = dp(10).toFloat() }, null)
            setOnClickListener { box.dismiss(); show(t) }
            addView(TextView(this@BrowserActivity).apply {
                text = t.title.ifBlank { short(t.url) } + "\n" + (if (t.secret) "Private" else "") + (if (t.secret && t.url.isNotEmpty()) ", " else "") + short(t.url)
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                textSize = 16f
                setTextColor(getColor(R.color.ink))
                setPadding(dp(14), dp(10), 0, dp(10))
            }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(ImageButton(this@BrowserActivity).apply {
                setImageResource(R.drawable.ic_close)
                imageTintList = ColorStateList.valueOf(getColor(R.color.ink))
                contentDescription = "Close ${t.title}"
                background = RippleDrawable(ColorStateList.valueOf(0x33888888), null, null)
                setOnClickListener { val last = tabs.size == 1; close(t); if (last) box.dismiss() else list.removeView(parent as View) }
            }, dp(48), dp(48))
        }, MATCH_PARENT, WRAP_CONTENT)
        box = AlertDialog.Builder(this).setTitle("Tabs").setView(ScrollView(this).apply { addView(list) })
            .setPositiveButton("New tab") { _, _ -> open(null) }
            .setNeutralButton("Private tab") { _, _ -> openPrivate() }
            .setNegativeButton("Close all") { _, _ -> tabs.toList().forEach { close(it) } }.show()
    }

    private fun openPrivate() {
        if (privatePossible) open(null, true) else say("Private tabs need a newer “Android System WebView”. Update it in the Play Store.")
    }

    private fun home(t: Tab) {
        val saved = bookmarks()
        val list = (0 until saved.length()).map { saved.getJSONObject(it) }.map { it.getString("title") to it.getString("url") }
        val sites = list + listOf("YouTube" to "https://m.youtube.com/", "Instagram" to "https://www.instagram.com/", "TikTok" to "https://www.tiktok.com/",
            "Facebook" to "https://m.facebook.com/", "Vimeo" to "https://vimeo.com/", "DuckDuckGo" to "https://duckduckgo.com/")
        val dark = resources.configuration.uiMode and 0x30 == 0x20
        val (ground, deck, ink) = if (dark) Triple("#0d1f38", "#15304f", "#e8f0fa") else Triple("#e6edf5", "#fff", "#0f2a4d")
        val links = sites.joinToString("") { (n, u) -> "<a href=\"${TextUtils.htmlEncode(u)}\">${TextUtils.htmlEncode(n)}</a>" }
        t.url = ""
        t.title = if (t.secret) "Private tab" else "New tab"
        val words = if (t.secret) "Private tab. Haul does not remember what you open here, and the sites forget you when you close the last private tab. They can still see your internet address, unless a VPN hides it."
            else "Open a page and play the video. Haul shows a button as soon as it finds something, and then you choose the version you want."
        t.web.loadDataWithBaseURL(null, """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>New tab</title>
            <style>body{margin:0;padding:26px 18px;background:$ground;color:$ink;font:17px/1.45 sans-serif}p{margin:0 0 20px}div{display:grid;grid-template-columns:1fr 1fr;gap:10px}
            a{background:$deck;color:$ink;text-decoration:none;padding:16px;border-radius:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}</style>
            <p>$words</p><div>$links</div>""", "text/html", "utf-8", null)
    }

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
        tab.url = url
        tab.web.loadUrl(url)
        tab.web.requestFocus()
        paint()
    }

    /** Without the VPN that you asked for, no page may stay alive: even a stopped page can load something again. */
    fun applyNetwork() = runOnUiThread {
        val ok = Engine.browserAllowed
        ServiceWorkerController.getInstance().serviceWorkerWebSettings.blockNetworkLoads = !ok
        if (privatePossible && PRIVATE in ProfileStore.getInstance().allProfileNames) ProfileStore.getInstance().getProfile(PRIVATE)?.serviceWorkerController?.serviceWorkerWebSettings?.blockNetworkLoads = !ok
        if (!ok && !shut) {
            sleep()
            endSheet()
            seek.visibility = View.GONE
            shut = true
            endFull()
            holder.removeAllViews()
            tabs.forEach { it.web.destroy() }
            tabs.clear()
            forgetPrivate()
            progress.visibility = View.GONE
            grab.visibility = View.GONE
            address.setText("")
        } else if (ok && shut) {
            shut = false
            wake()
        }
        blocked.visibility = if (ok) View.GONE else View.VISIBLE
    }

    private fun paint() {
        if (!::tab.isInitialized || shut) return
        if (!address.hasFocus()) address.setText(short(tab.url))
        count.text = tabs.size.toString()
        val known = KNOWN.containsMatchIn(Uri.parse(tab.url).host ?: "")
        val n = synchronized(tab.found) { tab.found.size }
        grab.text = if (signin.isNotEmpty()) "I am signed in" else if (n > 0) "Download ($n)" else "Download"
        grab.visibility = if (sheet == null && (signin.isNotEmpty() || n > 0 || known)) View.VISIBLE else View.GONE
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
            if (u.scheme == "http" || u.scheme == "https") return false
            if (u.scheme == "magnet") choose(JSONObject().put("page", true).put("url", u.toString()))
            else if (request.hasGesture()) say("This link wants to open another app. Haul stays here.")
            return true
        }

        override fun onPageStarted(view: WebView, url: String, icon: Bitmap?) {
            if (!url.startsWith("http")) return
            if (!t.emptied) synchronized(t.found) { t.found.clear() }
            t.emptied = false
            t.url = url
            if (t === tab) paint()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, reload: Boolean) {
            if (!url.startsWith("http")) return
            t.url = url  // also when a page changes its address without loading, like YouTube
            if (t === tab) paint()
        }

        override fun onPageFinished(view: WebView, url: String) {
            if (url.startsWith("http")) {
                if (!t.secret) remember(view.title ?: "", url)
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
            progress.progress = n
            progress.visibility = if (n < 100) View.VISIBLE else View.GONE
        }
        override fun onReceivedTitle(view: WebView, title: String?) { t.title = title ?: "" }
        override fun onPermissionRequest(request: PermissionRequest) = request.deny()  // no camera, no microphone
        override fun onCreateWindow(view: WebView, dialog: Boolean, gesture: Boolean, result: Message): Boolean {
            if (!gesture) return false  // a pop-up you did not ask for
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
            window.decorView.systemUiVisibility = if (on) 0 else View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
        }
    }

    // downloading

    private fun showFound() {
        val t = tab
        val list = synchronized(t.found) { t.found.values.toList() }.sortedBy { listOf("m3u8", "mpd").indexOf(it.kind).let { i -> if (i < 0) 9 else i } }
        val known = KNOWN.containsMatchIn(Uri.parse(t.url).host ?: "")
        val name = { f: Found -> (Uri.parse(f.url).lastPathSegment ?: "video").take(50) + when (f.kind) { "m3u8", "mpd" -> "\nVideo, all qualities"; "video" -> "\nVideo or sound"; else -> "\n${f.kind.uppercase()} file" } }
        if (list.count { it.kind == "m3u8" || it.kind == "mpd" } == 1 && list.size == 1) return pick(t, list[0])
        val names = listOf("This page\nHaul looks for the video and its qualities") + list.map(name)
        if (known && list.isEmpty()) return choose(JSONObject().put("page", true).put("url", t.url))
        AlertDialog.Builder(this).setTitle("Download").setItems(names.toTypedArray()) { _, i ->
            if (i == 0) choose(JSONObject().put("page", true).put("url", t.url)) else pick(t, list[i - 1])
        }.show()
    }

    private fun pick(t: Tab, f: Found) = choose(JSONObject().put("url", f.url).put("ref", if (f.ref.startsWith("http")) f.ref else t.url).put("title", t.web.title ?: "Video")
        .put("agent", t.web.settings.userAgentString).put("cookies", cookies(f.url)))

    /** The sign-in for exactly this address, so that a video for members can be loaded. */
    private fun cookies(url: String): JSONArray {
        val u = Uri.parse(url)
        val mine = if (tab.secret) jar(tab).getCookie(url).orEmpty().split("; ").filter { '=' in it }.associate { it.substringBefore('=') to it.substringAfter('=') } else Cookies.of(url)
        return JSONArray(mine.map { (k, v) ->
            JSONObject().put("name", k).put("value", v).put("domain", u.host ?: "").put("path", "/").put("secure", u.scheme == "https")
        })
    }

    private fun file(t: Tab, url: String, agent: String, disposition: String?, type: String?, length: Long) {
        if (!url.startsWith("http")) return say("The page makes this file itself, so Haul can't load it.")
        choose(JSONObject().put("file", true).put("url", url).put("ref", t.url.ifEmpty { url }).put("title", URLUtil.guessFileName(url, disposition, type))
            .put("size", length).put("agent", agent).put("cookies", cookies(url)))
        if (t.web.copyBackForwardList().size == 0 && tabs.size > 1) close(t)  // a tab that was only opened for the file
    }

    private fun choose(m: JSONObject) {
        val url = m.getString("url")
        if (m.optBoolean("page") && !url.startsWith("magnet:")) {
            if (tab.secret) m.put("cookies", cookies(url))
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

    private fun menu(at: View) {
        if (shut) return
        PopupMenu(this, at).apply {
            val add = { text: String, then: () -> Unit -> menu.add(text).setOnMenuItemClickListener { then(); true } }
            add("New tab") { open(null) }
            add("New private tab") { openPrivate() }
            if (tab.web.canGoForward()) add("Forward") { tab.web.goForward() }
            if (tab.url.isNotEmpty()) {
                add("Load again") { tab.web.reload() }
                if (pagesOf("bookmarks").any { it.second == tab.url }) add("Remove bookmark") { forgetPage("bookmarks", tab.url); say("Bookmark removed") }
                else add("Add bookmark") { keep("bookmarks", tab.title, tab.url, 100); say("Bookmark added") }
                add("Find in this page") { seek.visibility = View.VISIBLE; seek.getChildAt(0).requestFocus(); getSystemService(InputMethodManager::class.java).showSoftInput(seek.getChildAt(0), 0) }
                add("Copy address") { copy(tab.url) }
            }
            add("Bookmarks") { listOfPages("bookmarks", "Bookmarks") }
            add("History") { listOfPages("history", "History") }
            add(if (tab.desktop) "Phone version of the page" else "Computer version of the page") { desktop() }
            add(if (blockAds) "Allow ads" else "Block ads") {
                blockAds = !blockAds
                Engine.prefs().edit().putBoolean("block_ads", blockAds).apply()
                tab.web.reload()
            }
            add("Search with") {
                val names = ENGINES.keys.toTypedArray()
                AlertDialog.Builder(this@BrowserActivity).setTitle("Search with").setSingleChoiceItems(names, maxOf(0, names.indexOf(Engine.prefs().getString("search", "")))) { d, i ->
                    Engine.prefs().edit().putString("search", names[i]).apply(); d.dismiss() }.show()
            }
            add("Clear browser data") { clear() }
            show()
        }
    }

    private fun desktop() {
        val s = tab.web.settings
        tab.desktop = !tab.desktop
        s.userAgentString = if (tab.desktop) s.userAgentString.replace(Regex("""\(Linux; Android [^)]*\)"""), "(X11; Linux x86_64)").replace(" Mobile ", " ") else
            WebSettings.getDefaultUserAgent(this).replace("; wv", "").replace(Regex("""Version/[\d.]+ """), "")
        tab.web.reload()
    }

    private fun bookmarks() = try { JSONArray(Engine.prefs().getString("bookmarks", "[]")) } catch (_: Exception) { JSONArray() }

    private fun pagesOf(where: String): List<Pair<String, String>> = try {
        JSONArray(Engine.prefs().getString(where, "[]")).let { a -> (0 until a.length()).map { a.getJSONObject(it) }.map { it.getString("title") to it.getString("url") } }
    } catch (_: Exception) { listOf() }

    private fun forgetPage(where: String, url: String) =
        Engine.prefs().edit().putString(where, JSONArray(pagesOf(where).filter { it.second != url }.map { JSONObject().put("title", it.first).put("url", it.second) }).toString()).apply()

    private fun remember(title: String, url: String) = keep("history", title, url, 200)

    private fun keep(where: String, title: String, url: String, most: Int) {
        val old = try { JSONArray(Engine.prefs().getString(where, "[]")) } catch (_: Exception) { JSONArray() }
        val all = listOf(JSONObject().put("title", title.ifBlank { short(url) }.take(120)).put("url", url)) +
            (0 until old.length()).map { old.getJSONObject(it) }.filter { it.getString("url") != url }
        Engine.prefs().edit().putString(where, JSONArray(all.take(most)).toString()).apply()
    }

    private fun listOfPages(where: String, title: String) {
        val all = pagesOf(where)
        if (all.isEmpty()) return say(if (where == "history") "Nothing here yet." else "Add one with the menu while a page is open.")
        AlertDialog.Builder(this).setTitle(title).setItems(all.map { it.first + "\n" + short(it.second) }.toTypedArray()) { _, i -> load(all[i].second) }
            .setNeutralButton("Delete") { _, _ ->
                val gone = BooleanArray(all.size)
                AlertDialog.Builder(this).setTitle("Delete which ones?").setMultiChoiceItems(all.map { it.first }.toTypedArray(), gone) { _, i, on -> gone[i] = on }
                    .setPositiveButton("Delete") { _, _ -> all.forEachIndexed { i, p -> if (gone[i]) forgetPage(where, p.second) } }
                    .setNeutralButton("Delete all") { _, _ -> Engine.prefs().edit().remove(where).apply() }.setNegativeButton("Cancel", null).show()
            }.setNegativeButton("Close", null).show()
    }

    private fun clear() {
        AlertDialog.Builder(this).setMessage("Delete history, cookies and saved pages? You are then signed out of every site. Bookmarks stay.").setNegativeButton("Cancel", null)
            .setPositiveButton("Delete") { _, _ ->
                Engine.prefs().edit().remove("history").apply()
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
            sheet != null -> endSheet()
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

    override fun onPause() { sleep(); if (!shut) tab.web.onPause(); super.onPause() }
    override fun onResume() { super.onResume(); if (!shut) tab.web.onResume(); applyNetwork() }

    override fun onDestroy() {
        Engine.watchers.remove(watcher)
        if (current === this) current = null
        endFull()
        endSheet()
        tabs.forEach { holder.removeView(it.web); it.web.destroy() }
        tabs.clear()
        forgetPrivate()
        super.onDestroy()
    }
}
