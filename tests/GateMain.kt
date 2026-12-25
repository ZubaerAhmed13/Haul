// Starts the gate on its own for tests/test_gate.py
import io.github.zubaerahmed13.haul.Gate
import java.net.*
fun main(a: Array<String>) {
    // As on the phone: can only send from one address, here 127.0.0.2
    val g = Gate { h, p -> if (h == "gone.test") throw java.io.IOException("x"); Socket().apply { bind(InetSocketAddress("127.0.0.2", 0)); connect(InetSocketAddress(if (h == "site.test") "127.0.0.1" else h, p), 5000) } }
    println(g.port); System.out.flush()
    while (true) { val l = readLine() ?: break; if (l == "drop") { g.drop(); println("dropped"); System.out.flush() } }
}
