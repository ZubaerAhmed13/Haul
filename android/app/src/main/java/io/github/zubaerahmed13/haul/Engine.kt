package io.github.zubaerahmed13.haul

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.system.Os
import android.system.OsConstants
import android.util.Log
import androidx.webkit.ProxyConfig
import androidx.webkit.ProxyController
import androidx.webkit.WebViewFeature
import com.yausername.aria2c.Aria2c
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.Socket
import java.net.URL
import java.security.KeyStore
import java.security.SecureRandom
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executor
import java.util.zip.ZipInputStream
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlin.concurrent.thread

/** Runs Haul's engine, the same Python program as on Mac and Windows, and talks to it inside the phone. */
object Engine {
    private const val TAG = "Haul"
    private lateinit var app: Context
    private val main = Handler(Looper.getMainLooper())
    private var process: Process? = null
    private var quitting = false
    private var tries = 0

    @Volatile var port = 0
        private set
    @Volatile var key = ""
        private set
    @Volatile var problem = ""
        private set
    /** Changes with every start of the engine, so that the window knows when to load again. */
    @Volatile var round = 0
        private set

    val data: File get() = File(app.noBackupFilesDir, "haul")
    val watchers = CopyOnWriteArrayList<() -> Unit>()

    /** The address of the VPN if this app's traffic goes through one. */
    @Volatile var vpn: String? = null
        private set
    /** "Only through my VPN" or Tor is on, so Haul's own browser needs a real VPN. */
    @Volatile var needVpn = false
        private set
    @Volatile private var vpnNet: Network? = null
    /** The browser has no connection of its own any more, everything goes through [gate]. */
    @Volatile private var gated = false
    private var gate: Gate? = null
    /** Only for the automatic tests: takes the ordinary connection for a VPN. */
    @Volatile var pretendVpn = false
    val browserAllowed get() = !needVpn || (vpn != null && gated)

    fun setNeedVpn(on: Boolean) {
        needVpn = on
        prefs().edit().putBoolean("need_vpn", on).apply()
        guardBrowser()
        tell()
    }

    private fun guardBrowser() { main.post {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.PROXY_OVERRIDE)) return@post  // then the browser stays shut
        val control = ProxyController.getInstance()
        if (needVpn && !gated) {
            val g = gate ?: Gate(::dialThroughVpn).also { gate = it }
            // No "direct" as a second choice: without the gate, nothing loads.
            control.setProxyOverride(ProxyConfig.Builder().addProxyRule("http://127.0.0.1:${g.port}").build(), app.mainExecutor()) {
                cutLoose()
                gated = needVpn
                if (!needVpn) guardBrowser() else tell()
            }
        } else if (!needVpn && gated) {
            gated = false
            control.clearProxyOverride(app.mainExecutor()) { tell() }
        }
    } }

    private fun Context.mainExecutor() = Executor { main.post(it) }

    /** Cuts every connection of this app that leaves the phone without the VPN's address, such as an idle one
     *  that the browser keeps from before. */
    private fun cutLoose() {
        for (name in File("/proc/self/fd").list() ?: return) try {
            if (!Os.readlink("/proc/self/fd/$name").startsWith("socket:")) continue
            ParcelFileDescriptor.fromFd(name.toInt()).use { copy ->
                val far = Os.getpeername(copy.fileDescriptor) as? InetSocketAddress ?: return@use
                val own = Os.getsockname(copy.fileDescriptor) as? InetSocketAddress ?: return@use
                if (!far.address.isLoopbackAddress && own.address.hostAddress != vpn) Os.shutdown(copy.fileDescriptor, OsConstants.SHUT_RDWR)
            }
        } catch (_: Exception) {}  // closed in the meantime, or not connected
    }

    /** Can only send from the address of the VPN. When the VPN is gone, that address is gone, and this fails. */
    private fun dialThroughVpn(host: String, port: Int): Socket {
        val net = vpnNet ?: throw IOException("no VPN")
        val own = InetAddress.getByName(vpn ?: throw IOException("no VPN"))
        var problem: IOException = IOException("$host has no address")
        for (ip in net.getAllByName(host)) {
            if (ip !is Inet4Address) continue
            val s = Socket()
            try {
                net.bindSocket(s)
                s.bind(InetSocketAddress(own, 0))
                s.connect(InetSocketAddress(ip, port), 20_000)
                s.tcpNoDelay = true
                if (vpnNet != net) throw IOException("the VPN is gone")
                return s
            } catch (e: IOException) {
                s.close()
                problem = e
            }
        }
        throw problem
    }

    /** Asked before every single thing the browser loads. */
    fun mayLoad() = !needVpn || (gated && vpnNet != null)

    fun begin(context: Context) {
        app = context.applicationContext
        data.mkdirs()
        needVpn = prefs().getBoolean("need_vpn", false)
        watchNetwork()
        if (needVpn) guardBrowser()
        start()
    }

    fun prefs() = app.getSharedPreferences("haul", Context.MODE_PRIVATE)

    fun start() {
        quitting = false
        if (process?.isAlive == true) return
        thread(name = "engine") { run() }
    }

    @Synchronized
    private fun run() {
        if (process?.isAlive == true || quitting) return
        try {
            YoutubeDL.init(app)
            FFmpeg.init(app)
            Aria2c.init(app)
            val home = unpack()
            File(data, "port.json").delete()
            val p = launch(home)
            process = p
            thread(name = "engine watch") {
                val code = p.waitFor()
                Log.i(TAG, "engine ended with $code")
                port = 0
                main.post { ended() }
            }
            for (i in 1..400) {
                Thread.sleep(100)
                if (!p.isAlive) return
                val info = try { JSONObject(File(data, "port.json").readText()) } catch (_: Exception) { continue }
                key = info.getString("token")
                port = info.getInt("port")
                if (get("/api/brief") != null) break
                port = 0
            }
            if (port == 0) throw IOException("the engine does not answer")
            tries = 0
            problem = ""
            round++
        } catch (e: Exception) {
            Log.e(TAG, "engine", e)
            problem = e.message ?: e.toString()
            process?.destroy()
        }
        tell()
    }

    private fun ended() {
        tell()
        if (quitting) return
        if (++tries > 6) {
            problem = "The download engine stops again and again. Restart your phone, or install Haul again."
            return tell()
        }
        main.postDelayed({ start() }, 700L * tries)
    }

    private fun tell() { main.post { watchers.forEach { it() } } }

    /** Haul's Python files come as one archive and are unpacked once per installed version. */
    private fun unpack(): File {
        val home = File(app.noBackupFilesDir, "program")
        val stamp = File(home, "stamp")
        val now = app.packageManager.getPackageInfo(app.packageName, 0).lastUpdateTime.toString()
        if (stamp.exists() && stamp.readText() == now) return home
        home.deleteRecursively()
        home.mkdirs()
        val root = home.canonicalPath + File.separator
        ZipInputStream(app.assets.open("haul.zip").buffered()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                val out = File(home, entry.name)
                if (!out.canonicalPath.startsWith(root)) throw IOException("bad file in the package")
                if (entry.isDirectory) out.mkdirs() else {
                    out.parentFile!!.mkdirs()
                    out.outputStream().use { zip.copyTo(it) }
                }
            }
        }
        stamp.writeText(now)
        return home
    }

    private fun launch(home: File): Process {
        val bin = app.applicationInfo.nativeLibraryDir
        val parts = File(app.noBackupFilesDir, "youtubedl-android/packages")
        val python = "$bin/libpython.so"
        val builder = ProcessBuilder(python, "-s", "$home/app/app.py")
            .redirectOutput(File("/dev/null")).redirectError(File(data, "start.log"))
        builder.environment().apply {
            put("LD_LIBRARY_PATH", listOf("python", "ffmpeg", "aria2c").joinToString(":") { "$parts/$it/usr/lib" })
            put("PYTHONHOME", "$parts/python/usr")
            put("PYTHONPATH", "$home/site")
            put("PYTHONUTF8", "1")
            put("PYTHONDONTWRITEBYTECODE", "1")
            put("SSL_CERT_FILE", "$home/site/certifi/cacert.pem")
            put("HOME", data.path)
            put("TMPDIR", app.cacheDir.path)
            put("HAUL_ANDROID", "1")
            put("HAUL_CHILD", "1")
            put("HAUL_NO_WINDOW", "1")
            put("HAUL_DATA", data.path)
            put("HAUL_FOLDER", File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "Haul").path)
            put("HAUL_PYTHON", python)
            put("HAUL_SITE", "$home/site")
            put("HAUL_FFMPEG", "$bin/libffmpeg.so")
            put("HAUL_QJS", "$bin/libqjs.so")
            put("HAUL_ARIA2C", "$bin/libaria2c.so")
            put("HAUL_TUNNEL", File(data, "tunnel").path)
            put("HAUL_KEY", vaultKey())
        }
        return builder.start()
    }

    fun quit() {
        quitting = true
        process?.destroy()
        port = 0
    }

    // talking to it

    private fun open(path: String): HttpURLConnection {
        val c = URL("http://127.0.0.1:$port$path").openConnection(Proxy.NO_PROXY) as HttpURLConnection
        c.connectTimeout = 3000
        c.readTimeout = 20000
        c.setRequestProperty("X-Token", key)
        return c
    }

    fun get(path: String): JSONObject? = try {
        val c = open(path)
        if (c.responseCode == 200) JSONObject(c.inputStream.bufferedReader().readText()) else null
    } catch (_: Exception) { null }

    fun post(path: String, body: ByteArray = "{}".toByteArray(), headers: Map<String, String> = emptyMap()): JSONObject? = try {
        val c = open(path)
        c.requestMethod = "POST"
        c.doOutput = true
        headers.forEach { (k, v) -> c.setRequestProperty(k, v) }
        c.outputStream.use { it.write(body) }
        JSONObject((if (c.responseCode < 400) c.inputStream else c.errorStream).bufferedReader().readText())
    } catch (_: Exception) { null }

    // the VPN

    private fun watchNetwork() {
        lookAtNetwork()
        val cm = app.getSystemService(ConnectivityManager::class.java)
        cm.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = lookAtNetwork()
            override fun onLost(network: Network) = lookAtNetwork()
            override fun onCapabilitiesChanged(network: Network, c: NetworkCapabilities) = lookAtNetwork()
            override fun onLinkPropertiesChanged(network: Network, l: LinkProperties) = lookAtNetwork()
        })
    }

    @Synchronized
    private fun lookAtNetworkNow(): Pair<Network, String>? {
        val cm = app.getSystemService(ConnectivityManager::class.java)
        val net = cm.activeNetwork ?: return null
        if (!pretendVpn && cm.getNetworkCapabilities(net)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) != true) return null
        val link = cm.getLinkProperties(net) ?: return null
        val outside = InetAddress.getByAddress(byteArrayOf(1, 1, 1, 1))
        if (link.routes.none { it.matches(outside) }) return null  // a VPN for a company network only
        return link.linkAddresses.map { it.address }.firstOrNull { it is Inet4Address }?.hostAddress?.let { net to it }
    }

    private val netLock = Any()
    fun lookAtNetwork() = synchronized(netLock) {
        val now = try { lookAtNetworkNow() } catch (e: Exception) { null }
        val file = File(data, "tunnel")
        if (now?.second != vpn || now?.first != vpnNet || !file.exists()) {
            vpnNet = now?.first
            vpn = now?.second
            Log.i(TAG, if (vpn != null) "VPN on" else "VPN off")
            val part = File(data, "tunnel.part")
            part.writeText(vpn ?: "")
            part.renameTo(file)
            if (needVpn) cutLoose()
            if (vpn == null) gate?.drop()
            tell()
        }
        Unit
    }

    // the key for saved sign-ins: sealed by the phone's own key store, which never gives its key away

    private fun vaultKey(): String {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val file = File(data, "key.sealed")
        val seal = store.getKey("haul", null) as? SecretKey
        if (seal != null && file.exists()) try {
            val raw = file.readBytes()
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.DECRYPT_MODE, seal, GCMParameterSpec(128, raw, 0, 12))
            return c.doFinal(raw, 12, raw.size - 12).toHex()
        } catch (e: Exception) {
            Log.w(TAG, "the sealed key does not open, starting with a new one", e)
        }
        val maker = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        maker.init(KeyGenParameterSpec.Builder("haul", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build())
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, maker.generateKey())
        val fresh = ByteArray(32).also { SecureRandom().nextBytes(it) }
        file.writeBytes(c.iv + c.doFinal(fresh))
        return fresh.toHex()
    }

    private fun ByteArray.toHex() = joinToString("") { "%02x".format(it) }
}
