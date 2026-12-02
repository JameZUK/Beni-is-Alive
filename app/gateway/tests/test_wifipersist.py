"""Wi-Fi persist: reads Beni's saved network and re-provisions it over the LAN, once per boot."""
import asyncio
import time

from beni import codec, proto, wifipersist


class St:
    def __init__(self, v):
        self.value = v


class Drive:
    state = "locked"


class FakeLink:
    state = "ready"

    def __init__(self, uptime_s):
        self.streams = {"status/scheduler/status": St({"timestampNs": int(uptime_s * 1e9)})}
        self.drive = Drive()
        self.sent = []
        self.events = []

    def _event(self, *a):
        self.events.append(a)

    async def request(self, path, data, timeout_ms=None):
        self.sent.append((path, data))
        if path == "nm/wifi_scan":
            body = proto.encode("NmWifiScanRspData", {"result": 0, "recentSsidLen": 4, "recentSsid": b"JMUK",
                                                      "recentPskLen": 12, "recentPsk": b"correcthorse"})
        else:
            body = b"\x08\x00"                       # result 0
        return "", proto.wrap(None, 7, body) if False else b"\x0a\x02\x08\x07\x12" + bytes([len(body)]) + body, 1.0


def test_runs_once_per_boot_and_never_leaks(tmp_path):
    link = FakeLink(60)
    w = wifipersist.WifiPersist(link, str(tmp_path))
    res = asyncio.run(w.maybe_run())
    assert res and res["ok"] and res["ssid"] == "JMUK" and "psk" not in res
    paths = [p for p, _ in link.sent]
    assert paths == ["nm/wifi_scan", "nm/wifi_connect", "nm/wifi_provision_start", "nm/wifi_provision_commit"]
    connect = proto.decode("NmWifiConnectReqData", link.sent[1][1])
    assert bytes.fromhex(connect["psk"]) == b"correcthorse" and connect["pskLen"] == 12 and connect["security"] == 3
    start = proto.decode("NmWifiProvisionStartReqData", link.sent[2][1])
    assert bytes.fromhex(start["mqttEndpoint"]) == wifipersist.BROKER.encode()
    assert asyncio.run(w.maybe_run()) is None                      # same boot: not again
    w2 = wifipersist.WifiPersist(link, str(tmp_path))              # survives a gateway restart
    assert asyncio.run(w2.maybe_run()) is None
    assert "correcthorse" not in repr(link.events) and "636f7272" not in repr(link.events)


def test_waits_for_uptime_and_skips_while_driving(tmp_path):
    link = FakeLink(5)
    w = wifipersist.WifiPersist(link, str(tmp_path))
    assert asyncio.run(w.maybe_run()) is None                      # just booted
    link = FakeLink(60)
    link.drive.state = "armed"
    assert asyncio.run(wifipersist.WifiPersist(link, None).maybe_run()) is None
