"""Wi-Fi passphrases must never leave the gateway (API, inspector, WebSocket, debug bundle)."""
from beni import codec, proto


def test_scan_reply_psk_redacted():
    data = proto.encode("NmWifiScanRspData", {"result": 0, "recentSsidLen": 4, "recentSsid": b"JMUK",
                                              "recentPskLen": 12, "recentPsk": b"hunter2hunte"})
    plain = proto.wrap("NmWifiScanRspData", 7, data)
    out = codec.decode_reply("nm/wifi_scan", plain)
    flat = repr(out)
    assert b"hunter2".hex() not in flat and "hunter2" not in flat
    assert out["_tags"] == codec.REDACTED
    assert out["recentPsk"] == codec.REDACTED and out["recentPskLen"] == 12 and out["_seq"] == 7


def test_redact_nested_and_lengths_kept():
    o = codec.redact({"a": [{"psk": "aa", "pskLen": 1, "password": "x"}], "ssid": "4a4d554b"})
    assert o == {"a": [{"psk": codec.REDACTED, "pskLen": 1, "password": codec.REDACTED}], "ssid": "4a4d554b"}


def test_secret_topics():
    assert codec.is_secret_topic("app/cmd/nm/wifi_connect_req")
    assert codec.is_secret_topic("nm/wifi_scan_rsp")
    assert not codec.is_secret_topic("device/cmd/camera/record_rsp")


def test_reserved_buffers_zero_filled():
    """Beni drops nm requests whose fixed resv buffer is missing (live 2026-11-17)."""
    out = proto.decode("NmWifiScanReqData", codec.encode_request("nm/wifi_scan", {"maxCount": 3}, None))
    assert out["resv"] == "00" * 6 and out["maxCount"] == 3
    out = proto.decode("NmWifiProvisionResultReqData",
                       codec.encode_request("nm/wifi_provision_result", {"uuid": "11" * 16}, None))
    assert out["resv"] == "00" * 8
