package uk.co.jmuk.beni.pocket

import android.net.Network
import android.os.ParcelFileDescriptor
import android.util.Log

/**
 * Beni's hotspot as the network the gateway's sockets to Beni use (beni/netbind.py calls [bindFd] through
 * Chaquopy for every new socket). Android joins the hotspot as an app-only network that never becomes the
 * default, so mobile data stays the default route (Claude, from the brain) and only the bound sockets reach Beni.
 */
object PocketNet {
    private const val TAG = "BeniPocket"

    /** Beni's hotspot while the phone is on it (set by [PocketService]), else null. */
    @Volatile
    var network: Network? = null

    /** Bind a not-yet-connected socket (by fd) to Beni's hotspot. False when the phone isn't on it. */
    @JvmStatic
    fun bindFd(fd: Int): Boolean {
        val net = network ?: return false
        return try {
            // fromFd dup()s: binding the duplicate binds the same socket; closing it leaves Python's fd open.
            ParcelFileDescriptor.fromFd(fd).use { net.bindSocket(it.fileDescriptor) }
            true
        } catch (e: Exception) {
            Log.w(TAG, "bindSocket: ${e.message}")
            false
        }
    }
}
