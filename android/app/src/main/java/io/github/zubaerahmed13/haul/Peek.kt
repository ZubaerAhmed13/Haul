package io.github.zubaerahmed13.haul

import android.annotation.SuppressLint
import android.app.Activity
import android.net.Uri
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebSettingsCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream

/**
 * Opens one Instagram post in Haul's browser, out of sight, and reads which versions it has. Instagram refuses the
 * engine on phones, but not a browser. The same rules hold as for every page: with "only through my VPN" it has no other way out.
 */
object Peek {
    /** For tests: another address that counts as Instagram. */
    var stand = ""
    private val POST = Regex("""^https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv)/([\w-]+)""", RegexOption.IGNORE_CASE)
    fun code(url: String) = POST.find(url)?.groupValues?.get(1)

    /** What the page that is open in this view knows about the post. */
    fun read(web: WebView, code: String, then: (String?) -> Unit) {
        val script = web.context.assets.open("post.js").bufferedReader().readText().substringAfter("*/")
        web.evaluateJavascript("(${script.trim()})(${JSONObject.quote(code)})") { answer ->
            then(try { JSONArray("[$answer]").let { if (it.isNull(0)) null else it.getString(0) } } catch (_: Exception) { null })
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    fun open(on: Activity, url: String, then: (String?) -> Unit) {
        val code = code(url)
        if (code == null || !Engine.browserAllowed) return then(null)
        val root = on.window.decorView as ViewGroup
        val web = WebView(on)
        var over = false
        fun end(text: String?) {
            if (over) return
            over = true
            root.removeView(web)
            web.destroy()
            then(text)
        }
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            loadsImagesAutomatically = false
            mediaPlaybackRequiresUserGesture = true
            setGeolocationEnabled(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            userAgentString = userAgentString.replace("; wv", "").replace(Regex("""Version/[\d.]+ """), "")
            if (WebViewFeature.isFeatureSupported(WebViewFeature.REQUESTED_WITH_HEADER_ALLOW_LIST)) WebSettingsCompat.setRequestedWithHeaderOriginAllowList(this, emptySet())
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) WebViewCompat.addDocumentStartJavaScript(web, BrowserActivity.NO_CALLS, setOf("*"))
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false)
        web.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) = request.deny()
        }
        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                if (Engine.mayLoad()) null else WebResourceResponse("text/plain", "utf-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0)))
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = request.url.scheme !in setOf("http", "https")
            override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean { end(null); return true }
        }
        // It needs a place in the window, or Android would put its page to sleep.
        web.visibility = View.INVISIBLE
        root.addView(web, 0, ViewGroup.LayoutParams(1080, 1920))
        web.loadUrl(if (BuildConfig.DEBUG && stand.isNotEmpty()) "$stand/p/$code/" else "https://www.instagram.com/${if (url.contains("/p/")) "p" else "reel"}/$code/")
        fun look(left: Int) {
            if (over) return
            if (left == 0 || on.isDestroyed || !Engine.browserAllowed || Uri.parse(web.url ?: "").path?.startsWith("/accounts/login") == true) return end(null)
            read(web, code) { text -> if (text != null) end(text) else web.postDelayed({ look(left - 1) }, 600) }
        }
        web.postDelayed({ look(45) }, 900)
    }
}
