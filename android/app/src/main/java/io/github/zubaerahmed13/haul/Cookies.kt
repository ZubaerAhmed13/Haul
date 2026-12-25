package io.github.zubaerahmed13.haul

import android.system.Os
import android.webkit.CookieManager
import java.io.File

/** Hands sign-ins made in Haul's browser to the engine, which encrypts them within a second. */
object Cookies {
    private const val KEY = "signed_sites"

    fun siteOf(url: String?): String {
        val host = android.net.Uri.parse(url ?: "").host ?: return ""
        if (host.all { it.isDigit() || it == '.' }) return host
        val parts = host.split(".")
        val n = if (parts.size > 2 && parts.last().length == 2 && parts[parts.size - 2].length <= 3) 3 else 2  // bbc.co.uk
        return parts.takeLast(n).joinToString(".")
    }

    /** Sites whose sign-in the engine may use: only those where you signed in for Haul or picked a video. */
    fun use(site: String) {
        if (site.isEmpty()) return
        val p = Engine.prefs()
        p.edit().putStringSet(KEY, p.getStringSet(KEY, emptySet())!! + site).apply()
        export()
    }

    fun export() {
        val sites = Engine.prefs().getStringSet(KEY, emptySet())!!
        if (sites.isEmpty()) return
        val lines = StringBuilder("# Netscape HTTP Cookie File\n")
        for (site in sites) for ((name, value) in of("https://www.$site/") + of("https://$site/"))
            lines.append(".$site\tTRUE\t/\tTRUE\t0\t$name\t$value\n")
        val file = File(Engine.data, "cookies.txt")
        val part = File(Engine.data, "cookies.txt.part")
        part.writeText(lines.toString())
        Os.chmod(part.path, 384)  // 0600
        part.renameTo(file)
    }

    fun of(url: String): Map<String, String> = (CookieManager.getInstance().getCookie(url) ?: "").split("; ")
        .filter { '=' in it }.associate { it.substringBefore('=').trim() to it.substringAfter('=') }
        .filter { (k, v) -> k.isNotEmpty() && (k + v).none { it == '\t' || it == '\n' || it == '\r' } }

    fun forget(then: () -> Unit) {
        Engine.prefs().edit().remove(KEY).apply()
        for (name in listOf("cookies.txt", "cookies.txt.part", "cookies.enc")) File(Engine.data, name).delete()
        CookieManager.getInstance().removeAllCookies { CookieManager.getInstance().flush(); then() }
    }
}
