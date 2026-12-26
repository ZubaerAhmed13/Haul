package io.github.zubaerahmed13.haul

import android.annotation.SuppressLint
import android.app.Activity
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.security.SecureRandom

/** Asks a page and the players embedded in it. What comes back was written by the page, so it is never more than a suggestion. */
class Pages(private val web: WebView) {
    companion object {
        /** A page can't guess this name, and the script takes it away before the page starts. */
        private val name = "h" + ByteArray(12).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        private var agent = ""
        fun asset(web: WebView, file: String) = web.context.assets.open(file).bufferedReader().use { it.readText() }
        fun watch(web: WebView) = asset(web, "watch.js").replace("globalThis.HaulWatch = ", "return ")
    }

    private val screen = Handler(Looper.getMainLooper())
    private var frames = mutableListOf<JavaScriptReplyProxy>()
    private val silent = HashMap<JavaScriptReplyProxy, Int>()
    private val waiting = HashMap<String, (JavaScriptReplyProxy, String?) -> Unit>()
    private var top: JavaScriptReplyProxy? = null
    private var count = 0

    init {
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) && WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            if (agent.isEmpty()) agent = asset(web, "agent.js").replace("@NAME@", name).replace("/*WATCH*/", watch(web)).replace("/*PAGE*/", asset(web, "page.js"))
            WebViewCompat.addWebMessageListener(web, name, setOf("*")) { _, message, _, main, back ->
                val m = try { JSONObject(message.data ?: "") } catch (_: Exception) { return@addWebMessageListener }
                if (m.optBoolean("hello")) {
                    if (main) { frames.clear(); silent.clear(); top = back } else if (frames.size < 40) frames.add(back)
                } else waiting[m.optString("id")]?.invoke(back, if (m.isNull("out")) null else m.optString("out"))
            }
            WebViewCompat.addDocumentStartJavaScript(web, agent, setOf("*"))
        }
    }

    private fun send(to: List<JavaScriptReplyProxy>, m: JSONObject, wait: Long, then: (List<String>) -> Unit) {
        if (to.isEmpty()) return then(listOf())
        val id = "q${++count}"
        val left = to.toMutableSet()
        val out = mutableListOf<String>()
        fun end() {
            if (waiting.remove(id) == null) return
            for (f in left) if (silent.merge(f, 1, Int::plus)!! > 1) frames.remove(f)  // this frame is gone
            then(out)
        }
        waiting[id] = { from, text ->
            if (left.remove(from)) { silent.remove(from); text?.let { out.add(it) } }
            if (left.isEmpty()) end()
        }
        val text = m.put("id", id).toString()
        for (f in to) try { f.postMessage(text) } catch (_: IllegalStateException) {}
        screen.postDelayed({ end() }, wait)
    }

    /** Runs code in the page itself. */
    fun run(code: String, then: (String?) -> Unit) = web.evaluateJavascript(code) { a ->
        then(try { JSONArray("[$a]").let { if (it.isNull(0)) null else it.get(0).toString() } } catch (_: Exception) { null })
    }

    /** What is playing here? One answer for the page, one for every embedded player. */
    fun look(then: (List<String>) -> Unit) = run("(() => { const w = (() => { ${watch(web)} })(); return JSON.stringify(w.look()) })()") { own ->
        send(frames.toList(), JSONObject().put("do", "look"), 900) { then(listOfNotNull(own) + it) }
    }

    fun words(call: String, args: JSONArray, then: (List<String>) -> Unit) = send(frames.toList(), JSONObject().put("do", "words").put("call", call).put("args", args), 700, then)

    /** A file that the page made itself, as a data: address. */
    fun file(url: String, then: (JSONObject?) -> Unit) = send(listOfNotNull(top) + frames, JSONObject().put("do", "file").put("url", url), 60_000) { all ->
        then(all.firstNotNullOfOrNull { a -> try { JSONObject(a).takeIf { it.has("data") || it.has("big") } } catch (_: Exception) { null } })
    }
}

/** Leads the translation of one page from a page of Haul out of sight, where the translator runs on this phone. */
@SuppressLint("SetJavaScriptEnabled")
class Translator(on: Activity, private val pages: () -> Pages?, private val shot: ((String) -> Unit) -> Unit, private val tell: (JSONObject) -> Unit) {
    private val root = on.window.decorView as ViewGroup
    private val web = WebView(on)
    private var ready = false
    private val later = mutableListOf<String>()
    private val home = "http://127.0.0.1:${Engine.port}/"
    val round = Engine.round

    init {
        web.settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        web.addJavascriptInterface(Door(), "HaulTr")
        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                if (request.url.toString().startsWith(home) || request.url.scheme in setOf("blob", "data")) null else WebResourceResponse("text/plain", "utf-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0)))
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
            override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
                tell(JSONObject().put("state", "error").put("error", "This phone has too little free memory for the translator.").put("gone", true))
                return true
            }
        }
        web.visibility = View.INVISIBLE
        root.addView(web, 0, ViewGroup.LayoutParams(1080, 1920))
        web.loadUrl("${home}tr/phone.html#key=${Engine.key}")
    }

    fun js(code: String) { if (ready) web.evaluateJavascript(code, null) else later.add(code) }
    fun start(to: String, from: String) = js("trStart(${JSONObject.quote(to)}, ${JSONObject.quote(from)})")
    fun end() { root.removeView(web); web.destroy() }

    private inner class Door {
        private fun answer(id: String, value: String?) = web.evaluateJavascript("trAnswer(${JSONObject.quote(id)}, ${if (value == null) "null" else JSONObject.quote(value)})", null)
        private fun here(f: () -> Unit) = web.post { if (web.url?.startsWith(home) == true) f() }
        @JavascriptInterface fun ready() = here { ready = true; later.forEach { web.evaluateJavascript(it, null) }; later.clear() }
        @JavascriptInterface fun run(id: String, code: String) = here { pages()?.run(code) { answer(id, it) } ?: answer(id, null) }
        @JavascriptInterface fun frames(id: String, m: String) = here {
            val o = JSONObject(m)
            pages()?.words(o.getString("call"), o.getJSONArray("args")) { answer(id, JSONArray(it).toString()) } ?: answer(id, null)
        }
        @JavascriptInterface fun shot(id: String, nothing: String) = here { shot { answer(id, it.ifEmpty { null }) } }
        @JavascriptInterface fun state(m: String) = here { tell(JSONObject(m)) }
    }
}
