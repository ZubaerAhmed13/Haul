package io.github.zubaerahmed13.haul

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Collections
import java.util.concurrent.Executors

/**
 * The only way out for the browser while "only through my VPN" is on. It listens inside the phone, and every
 * connection to the outside is made by [dial], which can only send from the address of the VPN.
 *
 * Tying the browser to the VPN with Android's own function is not enough: for a few hundredths of a second after
 * a VPN ends, Android sends new connections of such a program over the normal line.
 */
class Gate(private val dial: (host: String, port: Int) -> Socket) {
    private val door = ServerSocket(0, 64, InetAddress.getByAddress(byteArrayOf(127, 0, 0, 1)))
    private val workers = Executors.newCachedThreadPool { Thread(it, "gate").apply { isDaemon = true } }
    private val open = Collections.synchronizedSet(HashSet<Socket>())
    val port: Int get() = door.localPort

    init {
        workers.execute {
            while (true) {
                val s = try { door.accept() } catch (_: Exception) { if (door.isClosed) break else continue }
                workers.execute { serve(s) }
            }
        }
    }

    /** The VPN is gone: nothing may stay connected. */
    fun drop() = synchronized(open) { open.toList() }.forEach(::shut)

    private fun shut(s: Socket) {
        open.remove(s)
        try { s.close() } catch (_: Exception) {}
    }

    private fun serve(inside: Socket) {
        open.add(inside)
        var outside: Socket? = null
        try {
            inside.soTimeout = 60_000
            val input = inside.getInputStream()
            val lines = head(input).split("\r\n")
            val (method, target) = lines[0].split(" ").also { if (it.size != 3) throw IOException("no request") }
            val first: ByteArray
            val host: String
            val port: Int
            if (method == "CONNECT") {
                host = target.substringBeforeLast(":").trim('[', ']')
                port = target.substringAfterLast(":").toInt()
                first = ByteArray(0)
            } else {
                val m = ADDRESS.matchEntire(target) ?: throw IOException("no address")
                host = m.groupValues[1].trim('[', ']')
                port = m.groupValues[2].ifEmpty { "80" }.toInt()
                // One request for each connection, so that no request can end up at the wrong site.
                val rest = lines.drop(1).filter { it.isNotEmpty() && !SKIP.containsMatchIn(it) }
                first = (listOf("$method ${m.groupValues[3].ifEmpty { "/" }} HTTP/1.1") + rest + "Connection: close" + "" + "").joinToString("\r\n").toByteArray(Charsets.ISO_8859_1)
            }
            val far = dial(host, port)
            outside = far
            open.add(far)
            val back = inside.getOutputStream()
            if (method == "CONNECT") back.write("HTTP/1.1 200 OK\r\n\r\n".toByteArray()) else far.getOutputStream().write(first)
            inside.soTimeout = 0
            val out = far.getOutputStream()
            val answer = far.getInputStream()
            workers.execute {
                pump(input, out)
                try { far.shutdownOutput() } catch (_: Exception) {}
            }
            pump(answer, back)
        } catch (_: Exception) {
            if (outside == null) try { inside.getOutputStream().write("HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray()) } catch (_: Exception) {}
        } finally {
            shut(inside)
            outside?.let(::shut)
        }
    }

    private fun head(input: InputStream): String {
        val out = ByteArrayOutputStream()
        var end = 0
        while (end < 4) {
            val b = input.read()
            if (b < 0 || out.size() > 300_000) throw IOException("no request")
            out.write(b)
            end = if (b == (if (end % 2 == 0) 13 else 10)) end + 1 else if (b == 13) 1 else 0
        }
        return out.toString("ISO-8859-1")
    }

    private fun pump(from: InputStream, to: OutputStream) {
        val buffer = ByteArray(32768)
        try {
            while (true) {
                val n = from.read(buffer)
                if (n < 0) break
                to.write(buffer, 0, n)
            }
        } catch (_: Exception) {}  // either side can close at any moment
    }

    private companion object {
        val ADDRESS = Regex("""http://(\[[^\]]+]|[^/:?#]+)(?::(\d+))?(.*)""", RegexOption.IGNORE_CASE)
        val SKIP = Regex("^(proxy-[a-z-]+|connection|keep-alive):", RegexOption.IGNORE_CASE)
    }
}
