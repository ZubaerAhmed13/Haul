package io.github.zubaerahmed13.haul

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.VpnService
import android.os.ParcelFileDescriptor

/** A pretend VPN that swallows everything, to prove that nothing goes around it. */
class TestVpn : VpnService() {
    private var line: ParcelFileDescriptor? = null
    override fun onStartCommand(intent: Intent?, flags: Int, id: Int): Int {
        line?.close()
        line = if (intent?.action == "on") Builder().setSession("Test").addAddress("10.99.0.2", 32).addRoute("0.0.0.0", 0).setMtu(1400).establish() else null
        if (intent?.action != "on") stopSelf()
        return START_NOT_STICKY
    }
}

class TestSwitch : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val what = intent.getStringExtra("vpn")
        intent.getStringExtra("instagram")?.let { Peek.stand = it; return }
        if (what == "pretend" || what == "honest") {
            Engine.pretendVpn = what == "pretend"
            Engine.lookAtNetwork()
            return
        }
        VpnService.prepare(context)  // the test has already given the permission; this makes it count
        context.startService(Intent(context, TestVpn::class.java).setAction(intent.getStringExtra("vpn")))
    }
}
