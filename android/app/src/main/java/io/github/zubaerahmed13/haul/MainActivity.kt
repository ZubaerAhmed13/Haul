package io.github.zubaerahmed13.haul

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.DownloadManager
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.MimeTypeMap
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.io.File
import kotlin.concurrent.thread

/** The window with your downloads. It shows the same interface as on the computer, in its phone layout. */
class MainActivity : Activity() {
    companion object {
        private const val FOLDER = 1
        private const val BROWSE = 2
        private const val ASK_NOTIFY = 3
        private const val ASK_FILES = 4
    }

    private lateinit var web: WebView
    private lateinit var wait: TextView
    private var round = -1
    private var ready = false
    private val later = mutableListOf<String>()
    private var package_: File? = null
    private val watcher: () -> Unit = { look() }

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        web = WebView(this).apply {
            setBackgroundColor(getColor(R.color.ground))
            visibility = View.INVISIBLE
            overScrollMode = View.OVER_SCROLL_NEVER
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                allowFileAccess = false
                allowContentAccess = false
                cacheMode = WebSettings.LOAD_NO_CACHE
                textZoom = (100 * resources.configuration.fontScale).toInt().coerceAtMost(130)
            }
            addJavascriptInterface(Bridge(), "HaulAndroid")
            webViewClient = Inside()
            webChromeClient = Questions()
        }
        wait = TextView(this).apply {
            gravity = Gravity.CENTER
            textSize = 17f
            setPadding(60, 60, 60, 60)
            setTextColor(getColor(R.color.ink))
            text = "Haul is starting"
        }
        setContentView(FrameLayout(this).apply { addView(web); addView(wait) })
        Engine.watchers.add(watcher)
        Engine.start()
        look()
        if (Build.VERSION.SDK_INT <= 29 && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), ASK_FILES)
        if (saved == null) take(intent)
    }

    override fun onDestroy() {
        Engine.watchers.remove(watcher)
        web.destroy()
        super.onDestroy()
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
        Lock.back()
        hide()
        Engine.start()
        js("window.haulResume?.()")
    }

    override fun onPause() {
        Lock.paused()
        web.onPause()
        super.onPause()
    }

    /** With a password, the overview of open apps does not show your downloads. */
    private fun hide() {
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(Lock.after < 0)
        else if (Lock.after >= 0) window.addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE) else window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE)
    }

    private fun look() {
        if (Engine.port == 0) {
            if (Engine.problem.isNotEmpty()) wait.text = "Haul could not start.\n\n${Engine.problem}"
            return
        }
        if (round == Engine.round) return
        round = Engine.round
        ready = false
        // The number makes it a new address, because the part behind the # alone does not load anything.
        web.loadUrl("http://127.0.0.1:${Engine.port}/?round=$round#key=${Engine.key}")
    }

    private fun own(url: Uri?) = url?.scheme == "http" && url.host == "127.0.0.1" && url.port == Engine.port

    private inner class Inside : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = !own(request.url)
        override fun onPageFinished(view: WebView, url: String) {
            if (!own(Uri.parse(url)) || ready) return
            ready = true
            wait.visibility = View.GONE
            web.visibility = View.VISIBLE
            // The interface needs a moment for its first look at the list.
            web.postDelayed({ later.toList().also { later.clear() }.forEach { js(it) } }, 900)
        }
        override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
            recreate()  // Android took back the memory; the downloads are not affected
            return true
        }
    }

    private inner class Questions : WebChromeClient() {
        override fun onJsConfirm(view: WebView, url: String, message: String, result: JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message).setPositiveButton("OK") { _, _ -> result.confirm() }
                .setNegativeButton("Cancel") { _, _ -> result.cancel() }.setOnCancelListener { result.cancel() }.show()
            return true
        }
        override fun onJsPrompt(view: WebView, url: String, message: String, default: String?, result: JsPromptResult): Boolean {
            val field = EditText(this@MainActivity).apply { setText(default ?: ""); setSelection(text.length) }
            val box = FrameLayout(this@MainActivity).apply { setPadding(50, 10, 50, 0); addView(field) }
            AlertDialog.Builder(this@MainActivity).setMessage(message).setView(box).setPositiveButton("OK") { _, _ -> result.confirm(field.text.toString()) }
                .setNegativeButton("Cancel") { _, _ -> result.cancel() }.setOnCancelListener { result.cancel() }.show()
            return true
        }
    }

    private fun js(code: String) = web.evaluateJavascript(code, null)
    private fun tell(code: String) { if (ready) js(code) else later.add(code) }
    private fun say(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (!ready) return super.onBackPressed()
        web.evaluateJavascript("window.haulBack?.() === true") { if (it != "true") moveTaskToBack(true) }
    }

    // what other apps send

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        take(intent)
    }

    private fun take(i: Intent?) {
        when (i?.action) {
            Intent.ACTION_SEND -> i.getStringExtra(Intent.EXTRA_TEXT)?.let { tell("haulShare(${JSONObject.quote(it.take(20000))})") }
            Intent.ACTION_VIEW -> {
                val u = i.data ?: return
                // Any app can send this, so it only fills in the link and waits for your tap.
                if (u.scheme == "content") torrent(u) else tell("haulOpen(${JSONObject.quote(u.toString().take(6000))})")
            }
            "open" -> i.getStringExtra("path")?.let { open(it) }
        }
    }

    private fun torrent(u: Uri) {
        thread {
            try {
                var name = "Torrent"
                contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) name = it.getString(0) ?: name }
                val raw = contentResolver.openInputStream(u)!!.use { it.readNBytesUpTo(20_000_000) }
                runOnUiThread {
                    AlertDialog.Builder(this).setTitle("Download this torrent?").setMessage(name).setNegativeButton("Cancel", null)
                        .setPositiveButton("Download") { _, _ ->
                            thread {
                                val r = Engine.post("/api/torrent-file", raw, mapOf("X-Name" to Uri.encode(name.removeSuffix(".torrent"))))
                                runOnUiThread { say(r?.optString("error")?.ifEmpty { "Added to your downloads" } ?: "Haul is still starting. Try again."); js("window.haulResume?.()") }
                            }
                        }.show()
                }
            } catch (e: Exception) {
                runOnUiThread { say("This file could not be opened.") }
            }
        }
    }

    private fun java.io.InputStream.readNBytesUpTo(most: Int): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(65536)
        while (true) {
            val n = read(buffer)
            if (n < 0) return out.toByteArray()
            out.write(buffer, 0, n)
            if (out.size() > most) throw java.io.IOException("too large")
        }
    }

    // what the interface asks for

    private inner class Bridge {
        @JavascriptInterface fun post(text: String) {
            val m = JSONObject(text)
            runOnUiThread { if (own(Uri.parse(web.url ?: ""))) act(m) }
        }
        @JavascriptInterface fun clipboard(): String = try {
            getSystemService(ClipboardManager::class.java).primaryClip?.getItemAt(0)?.coerceToText(this@MainActivity)?.toString()?.take(20000) ?: ""
        } catch (_: Exception) { "" }
    }

    private fun act(m: JSONObject) {
        when (m.getString("action")) {
            "open" -> open(m.getString("path"))
            "reveal" -> reveal(m.getString("path"))
            "share" -> withUri(m.getString("path")) { uri, type ->
                val i = Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                startActivity(Intent.createChooser(i, null))
            }
            "copy" -> getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Link", m.getString("text")))
            "folder" -> try {
                startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), FOLDER)
            } catch (_: ActivityNotFoundException) { say("This phone has no folder picker.") }
            "peek" -> { val id = m.getString("id"); Peek.open(this, m.getString("url")) { js("haulPeeked(${JSONObject.quote(id)}, ${if (it == null) "null" else JSONObject.quote(it)})") } }
            "browse" -> startActivityForResult(Intent(this, BrowserActivity::class.java), BROWSE)
            "signin" -> startActivityForResult(Intent(this, BrowserActivity::class.java).putExtra("signin", m.getString("site")), BROWSE)
            "signout" -> Cookies.forget { js("refresh()"); say("Signed out everywhere") }
            "vpn" -> try { startActivity(Intent(Settings.ACTION_VPN_SETTINGS)) } catch (_: ActivityNotFoundException) { startActivity(Intent(Settings.ACTION_SETTINGS)) }
            "net" -> {
                Engine.setNeedVpn(m.getBoolean("need"))
            }
            "work" -> {
                if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
                    requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), ASK_NOTIFY)
                try { DownloadService.start(this) } catch (e: IllegalStateException) { android.util.Log.w("Haul", "service", e) }
            }
            "install" -> install(File(m.getString("path")))
            "quit" -> { Engine.quit(); stopService(Intent(this, DownloadService::class.java)); finishAndRemoveTask() }
        }
    }

    private fun withUri(path: String, then: (Uri, String) -> Unit) {
        val type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(File(path).extension.lowercase()) ?: "application/octet-stream"
        MediaScannerConnection.scanFile(applicationContext, arrayOf(path), null) { _, uri ->
            runOnUiThread {
                if (uri == null) say("Android does not hand this file to other apps. You find it in the folder.") else try {
                    then(uri, type)
                } catch (_: ActivityNotFoundException) { say("No app on this phone opens this kind of file.") }
            }
        }
    }

    private fun open(path: String) {
        if (File(path).isDirectory) return reveal(path)
        withUri(path) { uri, type -> startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)) }
    }

    private fun reveal(path: String) {
        val file = File(path)
        val folder = if (file.isDirectory) file else file.parentFile ?: file
        val inside = folder.path.removePrefix(Environment.getExternalStorageDirectory().path).trim('/')
        val uri = DocumentsContract.buildDocumentUri("com.android.externalstorage.documents", "primary:$inside")
        try {
            startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, DocumentsContract.Document.MIME_TYPE_DIR).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (_: Exception) {
            try { startActivity(Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)) } catch (_: Exception) { say("Your files are in $inside") }
        }
    }

    private fun install(file: File) {
        package_ = file
        if (!packageManager.canRequestPackageInstalls()) {
            say("Allow Haul to install its own updates, then come back.")
            startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
            return
        }
        thread {
            val problem = try { InstallResult.install(this, file) } catch (e: Exception) { "The new Haul could not be installed: ${e.message}" }
            if (problem != null) runOnUiThread { say(problem) }
        }
    }

    override fun onRequestPermissionsResult(code: Int, names: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, names, results)
        if (code == ASK_FILES && results.firstOrNull() != PackageManager.PERMISSION_GRANTED) say("Without this permission Haul can't save files on your phone.")
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(code: Int, result: Int, d: Intent?) {
        super.onActivityResult(code, result, d)
        if (code == FOLDER && result == RESULT_OK) folder(d?.data ?: return)
        if (code == BROWSE) {
            if (d?.getBooleanExtra("signed", false) == true) tell("setTimeout(() => haulSignedIn(), 900)")
        }
    }

    /** Android lets apps save by themselves only below Download and Documents. */
    private fun folder(tree: Uri) {
        val id = DocumentsContract.getTreeDocumentId(tree)
        val root = Environment.getExternalStorageDirectory().path
        val path = when {
            id == "downloads" -> "$root/Download"
            id.startsWith("raw:") -> id.removePrefix("raw:")
            id.startsWith("primary:") -> "$root/" + id.removePrefix("primary:")
            else -> ""
        }
        if (!Regex("${Regex.escape(root)}/(Download|Documents)(/.*)?").matches(path)) return say("Android only lets Haul save inside Download or Documents. Choose a folder there.")
        js("haulFolder(${JSONObject.quote(path)})")
    }
}
