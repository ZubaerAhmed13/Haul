package io.github.zubaerahmed13.haul

import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors

/** Bookmarks, history and open tabs. The engine keeps them, encrypted; the history can have a password of its own. */
object Shelf {
    class Page(val title: String, val url: String, val at: Double = System.currentTimeMillis() / 1000.0) {
        fun json(): JSONObject = JSONObject().put("title", title).put("url", url).put("at", at)
    }

    @Volatile var marks = listOf<Page>()
    @Volatile var history = listOf<Page>()
    @Volatile var tabs = listOf<Page>()
    /** The history has a password that was not given yet. */
    @Volatile var locked = false
    @Volatile var ready = false
    private val line = Executors.newSingleThreadExecutor()

    private fun pages(a: JSONArray?) = (0 until (a?.length() ?: 0)).mapNotNull { a!!.optJSONObject(it) }.map { Page(it.optString("title"), it.optString("url"), it.optDouble("at", 0.0)) }

    /** Called away from the screen, whenever the engine has started or Haul was unlocked. */
    fun load() {
        moveIn()
        Lock.look().join()
        val o = Engine.get("/api/shelf") ?: return
        marks = pages(o.optJSONArray("marks"))
        history = pages(o.optJSONArray("history"))
        tabs = pages(o.optJSONArray("tabs"))
        locked = o.optBoolean("history_locked")
        ready = true
    }

    /** Until 1.6 these lists lay open in the settings of the app. */
    private fun moveIn() {
        val p = Engine.prefs()
        if (!p.contains("history") && !p.contains("bookmarks") && !p.contains("tabs")) return
        fun old(k: String) = pages(try { JSONArray(p.getString(k, "[]")) } catch (_: Exception) { null })
        val now = System.currentTimeMillis() / 1000.0
        val seen = old("history").mapIndexed { i, x -> Page(x.title, x.url, now - i) }
        val sent = Engine.post("/api/shelf", JSONObject().put("marks", list(old("bookmarks"))).put("visits", list(seen)).put("tabs", list(old("tabs"))).toString().toByteArray())
        if (sent != null && !sent.has("error")) p.edit().remove("history").remove("bookmarks").remove("tabs").apply()
    }

    private fun list(all: List<Page>) = JSONArray(all.map { it.json() })
    private fun send(o: JSONObject) = line.execute { Engine.post("/api/shelf", o.toString().toByteArray()) }

    fun visit(title: String, url: String) {
        val v = Page(title.take(200), url)
        if (!locked) history = (listOf(v) + history.filter { it.url != url }).take(500)
        send(JSONObject().put("visits", list(listOf(v))))
    }

    fun mark(title: String, url: String, on: Boolean) {
        marks = (if (on) listOf(Page(title.take(200), url)) else listOf()) + marks.filter { it.url != url }
        send(JSONObject().put("marks", list(marks)))
    }

    fun drop(url: String) {
        history = history.filter { it.url != url }
        send(JSONObject().put("drop", JSONArray(listOf(url))))
    }

    fun wipe() {
        history = listOf()
        send(JSONObject().put("wipe", true))
    }

    fun keepTabs(all: List<Page>) {
        tabs = all
        send(JSONObject().put("tabs", list(all)))
    }

    /** Tells null if the password was right, or what went wrong. */
    fun unlock(password: String): String? {
        val r = Engine.post("/api/unlock", JSONObject().put("password", password).put("history", true).toString().toByteArray()) ?: return "Haul does not answer. Try again."
        if (r.has("error")) return r.getString("error")
        load()
        return null
    }

    fun shut() {
        if (locked) return
        line.execute { Engine.post("/api/lock", "{\"history\":true}".toByteArray()); load() }
    }

    fun forgetAll() { marks = listOf(); history = listOf(); tabs = listOf(); ready = false }
}

/** Haul with a password locks itself after a while in the background. */
object Lock {
    /** Minutes, or -1 without a password. */
    @Volatile var after = -1
    @Volatile var forget = false
    private var left = 0L

    fun paused() { left = android.os.SystemClock.elapsedRealtime(); look() }

    /** You may have changed the settings in the meantime. */
    fun look() = kotlin.concurrent.thread(name = "lock") { Engine.get("/api/brief")?.let { after = it.optInt("lock_after", -1); forget = it.optBoolean("forget") } }

    /** True if it is locked now. */
    fun back(): Boolean {
        if (after <= 0 || left == 0L || android.os.SystemClock.elapsedRealtime() - left < after * 60_000L) return false
        left = 0L
        Shelf.forgetAll()
        Thread { Engine.post("/api/lock") }.start()
        return true
    }
}
