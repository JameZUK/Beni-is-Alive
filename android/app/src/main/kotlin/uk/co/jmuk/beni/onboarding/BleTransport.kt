package uk.co.jmuk.beni.onboarding

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import java.util.UUID

/**
 * Carries ProtocolV0 frames (see [Proto]) over Beni's GATT pipe: scan for a device whose MAC starts 38:B1:4E,
 * connect, write to FFF1, subscribe to FFF3, and reassemble notifications into whole frames. The pairing
 * ([AppHandshake]) runs on top of this. Callers must already hold the BLUETOOTH_SCAN/CONNECT (API 31+) or
 * BLUETOOTH + ACCESS_FINE_LOCATION (pre-31) runtime permissions.
 */
@SuppressLint("MissingPermission")
class BleTransport(private val context: Context) {
    companion object {
        const val TAG = "BeniOnb"
        const val MAC_PREFIX = "38:B1:4E"
        val FFF1: UUID = UUID.fromString("0000fff1-0000-1000-8000-00805f9b34fb") // write
        val FFF3: UUID = UUID.fromString("0000fff3-0000-1000-8000-00805f9b34fb") // notify
        val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
    }

    sealed class State {
        data object Idle : State()
        data object Scanning : State()
        data object Connecting : State()
        data object Ready : State()
        data class Error(val msg: String) : State()
        data object Disconnected : State()
    }

    private val mgr = context.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
    private val main = Handler(Looper.getMainLooper())
    private var gatt: BluetoothGatt? = null
    private var writeChar: BluetoothGattCharacteristic? = null
    private var device: BluetoothDevice? = null
    private var attempts = 0
    private val reasm = FrameReassembler()

    private val _frames = MutableSharedFlow<ByteArray>(extraBufferCapacity = 64)
    val frames: SharedFlow<ByteArray> = _frames
    private val _state = MutableStateFlow<State>(State.Idle)
    val state: StateFlow<State> = _state

    private val scanCb = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val dev = result.device ?: return
            Log.d(TAG, "saw ${dev.address} rssi=${result.rssi} name=${result.scanRecord?.deviceName}")
            if (dev.address?.uppercase()?.startsWith(MAC_PREFIX) == true) {
                Log.i(TAG, "found Beni ${dev.address} rssi=${result.rssi} name=${result.scanRecord?.deviceName}")
                stopScan()
                device = dev
                attempts = 0
                _state.value = State.Connecting
                connect()
            }
        }
        override fun onScanFailed(errorCode: Int) { _state.value = State.Error("scan failed ($errorCode)") }
    }

    private val gattCb = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            Log.i(TAG, "connection status=$status newState=$newState")
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                val ok = g.requestMtu(185) // ask for a bigger MTU so frames fit one write; discover after it settles
                if (!ok) g.discoverServices()
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                runCatching { g.close() }
                gatt = null
                if (status != 0 && attempts < 4 && device != null) {
                    Log.w(TAG, "connect failed (status $status); retry ${attempts + 1}/4")
                    main.postDelayed({ connect() }, 700)
                } else {
                    _state.value = if (status != 0) State.Error("connect failed (status $status)") else State.Disconnected
                }
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) {
            Log.i(TAG, "mtu=$mtu status=$status; discovering services")
            g.discoverServices()
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            Log.i(TAG, "services discovered (status=$status): ${g.services.joinToString { it.uuid.toString().substring(4, 8) }}")
            val notify = g.services.firstNotNullOfOrNull { it.getCharacteristic(FFF3) }
            writeChar = g.services.firstNotNullOfOrNull { it.getCharacteristic(FFF1) }
            if (notify == null || writeChar == null) {
                Log.e(TAG, "FFF1/FFF3 not found (write=${writeChar != null} notify=${notify != null})")
                _state.value = State.Error("FFF1/FFF3 not found"); return
            }
            Log.i(TAG, "FFF1+FFF3 found; enabling notifications")
            g.setCharacteristicNotification(notify, true)
            val cccd = notify.getDescriptor(CCCD)
            if (cccd == null) { _state.value = State.Ready; return }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
            } else {
                @Suppress("DEPRECATION")
                cccd.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                @Suppress("DEPRECATION")
                g.writeDescriptor(cccd)
            }
        }

        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, status: Int) {
            _state.value = State.Ready
        }

        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) {
            Log.d(TAG, "RX ${value.joinToString("") { "%02x".format(it) }}")
            for (f in reasm.feed(value)) _frames.tryEmit(f)
        }

        @Deprecated("pre-API 33 callback")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            @Suppress("DEPRECATION")
            val v = c.value ?: return
            for (f in reasm.feed(v)) _frames.tryEmit(f)
        }
    }

    fun scanAndConnect() {
        val scanner = mgr.adapter?.bluetoothLeScanner ?: run {
            Log.e(TAG, "no BLE scanner (Bluetooth off?)"); _state.value = State.Error("Bluetooth is off"); return
        }
        Log.i(TAG, "scanning for a device whose MAC starts $MAC_PREFIX")
        _state.value = State.Scanning
        val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build()
        scanner.startScan(null, settings, scanCb)
    }

    private fun stopScan() {
        runCatching { mgr.adapter?.bluetoothLeScanner?.stopScan(scanCb) }
    }

    private fun connect() {
        attempts++
        Log.i(TAG, "connecting (attempt $attempts) to ${device?.address}")
        gatt = device?.connectGatt(context, false, gattCb, BluetoothDevice.TRANSPORT_LE)
    }

    /** Write one whole ProtocolV0 frame to FFF1 (<= MTU, so a single write). */
    fun send(frame: ByteArray) {
        val g = gatt ?: return
        val c = writeChar ?: return
        Log.d(TAG, "TX ${frame.joinToString("") { "%02x".format(it) }}")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            g.writeCharacteristic(c, frame, BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE)
        } else {
            @Suppress("DEPRECATION")
            run {
                c.writeType = BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
                c.value = frame
                g.writeCharacteristic(c)
            }
        }
    }

    fun close() {
        stopScan()
        runCatching { gatt?.close() }
        gatt = null
        writeChar = null
    }
}
