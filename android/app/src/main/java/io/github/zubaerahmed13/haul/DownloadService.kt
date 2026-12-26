package io.github.zubaerahmed13.haul

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.MediaScannerConnection
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import org.json.JSONObject
import kotlin.concurrent.thread

/** Keeps downloads running while other apps are open, and shows how far they are. */
class DownloadService : Service() {
    companion object {
        private const val RUNNING = "running"
        private const val FINISHED = "finished"
        fun start(context: Context) {
            context.startForegroundService(Intent(context, DownloadService::class.java))
        }
        fun size(b: Double): String {
            var n = b
            var i = 0
            val units = listOf("B", "KB", "MB", "GB", "TB")
            while (n >= 1000 && i < 4) { n /= 1000; i++ }
            return if (i < 2 || n >= 100) "%.0f %s".format(n, units[i]) else "%.1f %s".format(n, units[i])
        }
    }

    private lateinit var manager: NotificationManager
    private var wake: PowerManager.WakeLock? = null
    private var wifi: WifiManager.WifiLock? = null
    @Volatile private var alive = true
    private var loop: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(RUNNING, "Running downloads", NotificationManager.IMPORTANCE_LOW))
        manager.createNotificationChannel(NotificationChannel(FINISHED, "Finished downloads", NotificationManager.IMPORTANCE_DEFAULT))
        wake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "haul:downloads")
        @Suppress("DEPRECATION")
        wifi = (applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager).createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "haul:downloads")
        listOf(wake?.let { { it.setReferenceCounted(false) } }, wifi?.let { { it.setReferenceCounted(false) } }).forEach { it?.invoke() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val first = progress("Getting ready", "", 0, true)
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, first, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE) else startForeground(1, first)
        if (intent?.action == "pause") thread { Engine.post("/api/all", """{"action":"pause"}""".toByteArray()) }
        if (loop == null) loop = thread(name = "notification") { follow() }
        return START_NOT_STICKY
    }

    private fun follow() {
        var known: MutableSet<String>? = null
        var idle = 0
        while (alive) {
            val b = Engine.get("/api/brief")
            if (b != null) {
                val ended = b.getJSONArray("ended")
                val all = (0 until ended.length()).map { ended.getJSONObject(it) }
                // While Haul is locked, its notifications tell no names, and what ended meanwhile comes afterwards.
                if (!b.optBoolean("locked")) known?.let { k -> all.filter { it.getString("id") !in k }.reversed().forEach { finished(it, b.optBoolean("notify")) } }
                // Something can end before this loop looks for the first time.
                if (!b.optBoolean("locked")) known = all.map { it.getString("id") }.toMutableSet()
                val running = b.getJSONArray("running")
                val waiting = b.getInt("waiting")
                hold(running.length() > 0)
                if (running.length() == 0 && waiting == 0 && b.getString("busy").isEmpty()) idle++ else {
                    idle = 0
                    show(b, running.length(), waiting)
                }
            } else idle++
            if (idle > 3) break
            try { Thread.sleep(1000) } catch (_: InterruptedException) { break }
        }
        hold(false)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun show(b: JSONObject, running: Int, waiting: Int) {
        val done = b.getDouble("done")
        val total = b.getDouble("total")
        val title = when {
            running == 1 -> b.getJSONArray("running").getString(0)
            running > 1 -> "$running downloads"
            b.optBoolean("blocked") -> "Waiting for your VPN"
            else -> "Waiting"
        }
        val text = listOf(if (running > 0) size(b.getDouble("speed")) + "/s" else "", if (total > 0) "${size(done)} of ${size(total)}" else "",
            if (waiting > 0) "$waiting waiting" else "").filter { it.isNotEmpty() }.joinToString(", ")
        manager.notify(1, progress(title, text, if (total > 0) (done / total * 100).toInt() else 0, running > 0 && total <= 0))
    }

    private fun progress(title: String, text: String, percent: Int, unknown: Boolean): Notification {
        val pause = PendingIntent.getService(this, 2, Intent(this, DownloadService::class.java).setAction("pause"), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, RUNNING).setSmallIcon(R.drawable.ic_down).setContentTitle(title).setContentText(text)
            .setProgress(100, percent, unknown).setOngoing(true).setOnlyAlertOnce(true).setShowWhen(false)
            .setColor(getColor(R.color.bar)).setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(openHaul(1, null))
            .addAction(Notification.Action.Builder(null, "Pause all", pause).build()).build()
    }

    private fun finished(j: JSONObject, notify: Boolean) {
        val path = j.optString("path").takeIf { it.isNotEmpty() && it != "null" }
        if (path != null) MediaScannerConnection.scanFile(applicationContext, arrayOf(path), null, null)  // for the gallery and music apps
        if (!notify) return
        val ok = j.getBoolean("ok")
        manager.notify(j.getString("id").hashCode(), Notification.Builder(this, FINISHED).setSmallIcon(R.drawable.ic_down)
            .setContentTitle(if (ok) "Download finished" else "Download failed").setContentText(j.getString("title")).setAutoCancel(true)
            .setColor(getColor(R.color.bar)).setVisibility(Notification.VISIBILITY_PRIVATE)
            .setContentIntent(openHaul(j.getString("id").hashCode(), if (ok) path else null)).build())
    }

    private fun openHaul(code: Int, path: String?): PendingIntent {
        val i = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (path != null) i.setAction("open").putExtra("path", path)
        return PendingIntent.getActivity(this, code, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    private fun hold(on: Boolean) {
        try {
            if (on) {
                wake?.acquire(10 * 60 * 1000L)  // renewed every second, so it ends by itself if something goes wrong
                if (wifi?.isHeld == false) wifi?.acquire()
            } else {
                if (wake?.isHeld == true) wake?.release()
                if (wifi?.isHeld == true) wifi?.release()
            }
        } catch (_: RuntimeException) {}
    }

    override fun onDestroy() {
        alive = false
        loop?.interrupt()
        hold(false)
        super.onDestroy()
    }
}
