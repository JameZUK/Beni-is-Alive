"""Schema registry + codec tests (pure stdlib; run with `python3 -m pytest` or `python3 -m unittest`
from app/gateway or the project root).

Ground truth: three BuilderInfo builders disassembled by hand (re_work/secure5/dis_f65a30.txt,
dis_f630a4.txt, dis_f62b08.txt) and real responses captured from our Beni (tag -> value). The payloads
are built here with an independent minimal encoder so the codec is not checked against itself."""
import importlib.util
import os
import struct
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATEWAY = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(GATEWAY))
if GATEWAY not in sys.path:
    sys.path.insert(0, GATEWAY)

from beni import proto  # noqa: E402

_RAW = os.path.join(os.path.dirname(proto.REGISTRY_PATH), "registry.json")
with open(_RAW, encoding="utf-8") as _fh:
    import json as _json
    REG = _json.load(_fh)                 # the app-extracted registry as generated (no firmware supplements)


# -- independent reference encoder (standard protobuf, nothing from beni.proto) ----------------
def v(n):
    n &= (1 << 64) - 1
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def fv(tag, n):                                # varint field
    return v(tag << 3) + v(n)


def fl(tag, payload):                          # length-delimited field
    return v(tag << 3 | 2) + v(len(payload)) + payload


def f32(tag, x):                               # fixed32 float field
    return v(tag << 3 | 5) + struct.pack("<f", x)


def build(tagvals):
    """{tag: int | bytes} -> message bytes (ints as varints, bytes length-delimited)."""
    return b"".join(fv(t, x) if isinstance(x, int) else fl(t, x) for t, x in tagvals.items())


def wrapped(seq, data):
    return fl(1, fv(1, seq)) + fl(2, data)


def layout(msg):
    return [(f["tag"], f["name"], f["type"], f["repeated"], f["message"]) for f in REG["messages"][msg]["fields"]]


# ------------------------------------------------------------------------------------------------
class RegistryShape(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(REG["version"], 1)
        self.assertEqual(len(REG["messages"]), 329)
        self.assertEqual(REG["packages"], ["md.protocol.cmd", "md.protocol.common", "md.protocol.data",
                                           "md.protocol.status"])
        self.assertEqual(REG["meta"]["problems"], [])
        self.assertEqual(REG["enums"], {})                 # md.protocol has no protobuf enums

    def test_wire_header_and_wrappers(self):
        self.assertEqual(layout("WireHeader"), [(1, "seqNum", "uint32", False, None)])
        wrappers = [n for n in REG["messages"] if n + "Data" in REG["messages"]]
        self.assertEqual(len(wrappers), 151)
        for n in wrappers:
            self.assertEqual(layout(n), [(1, "header", "message", False, "WireHeader"),
                                         (2, "data", "message", False, n + "Data")], n)

    def test_all_references_resolve(self):
        for n, m in REG["messages"].items():
            tags = [f["tag"] for f in m["fields"]]
            self.assertEqual(len(tags), len(set(tags)), n)
            for f in m["fields"]:
                if f["type"] == "message":
                    self.assertIn(f["message"], REG["messages"], "%s.%s" % (n, f["name"]))
                else:
                    self.assertIsNone(f["message"])
        for sect in ("commands", "streams", "device_requests"):
            for k, c in REG[sect].items():
                for key in ("req", "req_data", "rsp", "rsp_data", "message", "data"):
                    if c.get(key):
                        self.assertIn(c[key], REG["messages"], "%s %s.%s" % (sect, k, key))


class GroundTruthBuilders(unittest.TestCase):
    """Field tables read by hand from the disassembled BuilderInfo builders."""

    def test_nm_wifi_connect_req_data(self):                # dis_f65a30.txt
        self.assertEqual(layout("NmWifiConnectReqData"), [
            (1, "ssidLen", "uint32", False, None), (2, "ssid", "bytes", False, None),
            (3, "pskLen", "uint32", False, None), (4, "psk", "bytes", False, None),
            (5, "security", "uint32", False, None), (6, "timeoutSec", "uint32", False, None),
            (7, "uuid", "bytes", False, None), (8, "resv", "bytes", False, None)])
        self.assertEqual(REG["messages"]["NmWifiConnectReqData"]["builder"], "0xf65a30")

    def test_attest_req_data(self):                         # dis_f630a4.txt
        self.assertEqual(layout("DeviceSecurityDeviceAttestReqData"), [(1, "challenge", "bytes", False, None)])

    def test_activate_req_data(self):                       # dis_f62b08.txt
        self.assertEqual(layout("DeviceSecurityDeviceActivateReqData"), [
            (1, "requestId", "bytes", False, None), (2, "activatedAt", "uint64", False, None),
            (3, "activationToken", "string", False, None)])

    def test_provision_result_rsp_layout(self):
        self.assertEqual([(f["tag"], f["name"], f["type"]) for f in
                          REG["messages"]["NmWifiProvisionResultRspData"]["fields"]], [
            (1, "result", "uint32"), (2, "uuidMatch", "uint32"), (3, "state", "uint32"),
            (4, "failReason", "uint32"), (5, "uuid", "bytes"), (6, "ssidLen", "uint32"), (7, "ssid", "bytes"),
            (8, "ipv4", "bytes"), (9, "channel", "uint32"), (10, "rssi", "sint32"), (11, "resv", "bytes")])

    def test_max_len_from_app_ctors(self):
        f = {x["name"]: x.get("max_len") for x in REG["messages"]["NmWifiConnectReqData"]["fields"]}
        self.assertEqual((f["ssid"], f["psk"], f["uuid"], f["resv"]), (32, 64, 16, 4))
        f = {x["name"]: x.get("max_len") for x in REG["messages"]["NmWifiProvisionStartReqData"]["fields"]}
        self.assertEqual((f["uuid"], f["mqttEndpoint"], f["resv"], f["mqttResv"]), (16, 128, 7, 7))
        for m in REG["messages"].values():                  # max_len only ever on buffers
            for x in m["fields"]:
                if "max_len" in x:
                    self.assertIn(x["type"], ("bytes", "string"))


class RealResponses(unittest.TestCase):
    """Responses captured from our Beni (data part, tag -> value), wrapped as the device sends them."""

    def rsp(self, path, tagvals, seq=0x1234):
        got_seq, d = proto.unwrap_rsp(path, wrapped(seq, build(tagvals)))
        self.assertEqual(got_seq, seq)
        self.assertNotIn("_unknown", d)
        return d

    def test_get_version(self):
        d = self.rsp("common/get_version", {
            1: 0, 2: 1, 3: 0, 4: bytes.fromhex("30783330303100000000000000000000"),
            5: bytes.fromhex("00000000"), 6: bytes.fromhex("1a0a1c04"), 7: 0})
        self.assertEqual(d, {"retCode": 0, "majorVersion": 1, "minorVersion": 0,
                             "hardwareVersion": "30783330303100000000000000000000", "loaderVersion": "00000000",
                             "firmwareVersion": "1a0a1c04", "isMassProduct": 0})
        self.assertEqual(bytes.fromhex(d["hardwareVersion"]).rstrip(b"\0"), b"0x3001")
        # the buffer sizes the app's ctor enforces match what the device actually sent
        ml = {f["name"]: f.get("max_len") for f in proto.message_fields("CommonGetVersionRspData")}
        self.assertEqual((ml["hardwareVersion"], ml["loaderVersion"], ml["firmwareVersion"]), (16, 4, 4))

    def test_core_board_sn(self):
        d = self.rsp("security/core_board_sn", {1: 0, 2: b"MZHXDXXXXXXXXXXX"})
        self.assertEqual(d["retCode"], 0)
        self.assertEqual(bytes.fromhex(d["coreBoardSn"]), b"MZHXDXXXXXXXXXXX")
        self.assertEqual(len(bytes.fromhex(d["coreBoardSn"])),
                         {f["name"]: f.get("max_len") for f in proto.message_fields("DeviceSecurityCoreBoardSnRspData")}["coreBoardSn"])
        _, raw = proto.unwrap_rsp("security/core_board_sn", wrapped(1, build({1: 0, 2: b"MZHXDXXXXXXXXXXX"})),
                                  bytes_as="bytes")
        self.assertEqual(raw["coreBoardSn"], b"MZHXDXXXXXXXXXXX")

    def test_device_activation_state(self):
        d = self.rsp("security/device_activation_state", {1: 0, 2: 1, 3: 1794670263})
        self.assertEqual(d, {"retCode": 0, "state": 1, "stateChangedAt": 1794670263})

    def test_get_crypto_info(self):
        # batchId was captured truncated ("6c7a3130302d5052452d32303236303630312d303031..."): use that
        # prefix zero-filled to the 32-byte buffer the app expects; reserved is all zeros (13 bytes).
        batch = bytes.fromhex("6c7a3130302d5052452d32303236303630312d303031").ljust(32, b"\0")
        d = self.rsp("common/get_crypto_info", {1: 0, 2: 2, 3: 1, 4: batch, 5: b"\0" * 13})
        self.assertEqual((d["retCode"], d["cmdVersion"], d["isEncrypted"]), (0, 2, 1))
        self.assertEqual(bytes.fromhex(d["batchId"]).rstrip(b"\0"), b"lz100-PRE-20260601-001")
        self.assertEqual(d["reserved"], "00" * 13)

    def test_pre_record_get(self):
        d = self.rsp("camera/pre_record_get", {2: 0, 3: 0, 4: 30})
        self.assertEqual(d, {"retCode": 0, "enabled": 0, "durationS": 30})

    def test_wifi_provision_result(self):
        uuid = bytes(range(16))
        data = (fv(1, 0) + fv(2, 1) + fv(3, 3) + fv(4, 0) + fl(5, uuid) + fv(6, 6) + fl(7, b"HomeAP") +
                fl(8, bytes([192, 168, 1, 50])) + fv(9, 11) + fv(10, (61 << 1) - 1) + fl(11, b"\0" * 4))
        seq, d = proto.unwrap_rsp("app/cmd/nm/wifi_provision_result_req", wrapped(9, data))
        self.assertEqual(seq, 9)
        self.assertEqual(d["rssi"], -61)                    # sint32 zigzag
        self.assertEqual((d["result"], d["uuidMatch"], d["state"], d["failReason"], d["channel"]), (0, 1, 3, 0, 11))
        self.assertEqual(bytes.fromhex(d["ssid"])[:d["ssidLen"]], b"HomeAP")
        self.assertEqual(bytes.fromhex(d["ipv4"]), bytes([192, 168, 1, 50]))
        self.assertEqual(d["uuid"], uuid.hex())


class Encoding(unittest.TestCase):
    def test_wifi_connect_real_length_no_padding(self):
        uuid = bytes(range(16))
        data = {"ssidLen": 7, "ssid": b"HomeNet", "pskLen": 8, "psk": {"utf8": "password"}, "security": 3,
                "timeoutSec": 0, "uuid": uuid, "resv": b"\0" * 4}
        want = wrapped(5, fv(1, 7) + fl(2, b"HomeNet") + fv(3, 8) + fl(4, b"password") + fv(5, 3) + fv(6, 0) +
                       fl(7, uuid) + fl(8, b"\0" * 4))
        for path in ("nm/wifi_connect", "app/cmd/nm/wifi_connect_req", "/cmd/nm/wifi_connect_req",
                     "NmWifiConnectReq"):
            self.assertEqual(proto.wrap_req(path, 5, data), want, path)
        snake = {"ssid_len": 7, "ssid": "486f6d654e6574", "psk_len": 8, "psk": b"password", "security": 3,
                 "timeout_sec": 0, "uuid": uuid.hex(), "resv": [0, 0, 0, 0]}
        self.assertEqual(proto.wrap_req("nm/wifi_connect", 5, snake), want)

    def test_only_given_fields_in_tag_order(self):
        b = proto.encode("NmWifiConnectReqData", {"uuid": b"\x01", "ssidLen": 0})
        self.assertEqual(b, fv(1, 0) + fl(7, b"\x01"))

    def test_limits_and_errors(self):
        with self.assertRaises(proto.ProtoError):
            proto.encode("NmWifiConnectReqData", {"psk": b"x" * 65})          # app buffer is 64
        self.assertEqual(len(proto.encode("NmWifiConnectReqData", {"psk": b"x" * 65}, strict=False)), 67)
        for bad in ({"ssidLen": -1}, {"ssidLen": 1 << 32}, {"nope": 1}, {"ssid": "not hex"}, {"ssid": 5}):
            with self.assertRaises(proto.ProtoError, msg=repr(bad)):
                proto.encode("NmWifiConnectReqData", bad)
        with self.assertRaises(proto.ProtoError):
            proto.wrap_req("nm/wifi_connect", 0, {})                           # seqNum must be non-zero
        with self.assertRaises(proto.ProtoError):
            proto.command("no/such_command")
        with self.assertRaises(proto.ProtoError):
            proto.decode("NmWifiConnectReqData", b"\x12\x05ab")                # truncated

    def test_empty_request_still_carries_data(self):
        self.assertEqual(proto.wrap_req("common/get_version", 1), fl(1, fv(1, 1)) + fl(2, b""))

    def test_uint64_and_string(self):
        b = proto.encode("DeviceSecurityDeviceActivateReqData",
                         {"requestId": bytes(16), "activatedAt": 1794670263123, "activationToken": "tok-é"})
        self.assertEqual(b, fl(1, bytes(16)) + fv(2, 1794670263123) + fl(3, "tok-é".encode()))
        self.assertEqual(proto.decode("DeviceSecurityDeviceActivateReqData", b)["activationToken"], "tok-é")

    def test_packed_and_floats_roundtrip(self):
        x = {"trajectoryId": "00" * 16, "timeMs": [0, 100, 200], "bearingOffsetRad": [0.5, -1.25], "zoom": [1.0]}
        b = proto.encode("CameraRelativeTrajectoryReplayUploadAndStartReqData", x)
        self.assertIn(fl(8, v(0) + v(100) + v(200)), b)                       # packed uint32
        self.assertIn(fl(9, struct.pack("<ff", 0.5, -1.25)), b)               # packed float
        self.assertEqual(proto.decode("CameraRelativeTrajectoryReplayUploadAndStartReqData", b), x)
        # parsers must also accept the unpacked form of a packed field
        d = proto.decode("HmsActiveSnapshotData", fv(3, 7) + fv(3, 9) + fl(4, v(1) + v(300)))
        self.assertEqual((d["moduleIds"], d["faultCodes"]), ([7, 9], [1, 300]))

    def test_nested_repeated_messages(self):
        x = {"result": 0, "aps": [{"ssid": b"A".hex(), "rssi": -40}, {"ssid": b"B".hex(), "rssi": -70}]}
        names = {f["name"] for f in proto.message_fields("NmWifiApInfo")}
        self.assertTrue({"ssid", "rssi"} <= names)
        b = proto.encode("NmWifiScanRspData", x)
        d = proto.decode("NmWifiScanRspData", b)
        self.assertEqual(d["aps"], x["aps"])

    def test_unknown_fields_kept_and_reencoded(self):
        b = proto.encode("CommonGetVersionRspData", {"retCode": 0, "majorVersion": 1}) + fv(99, 5) + fl(98, b"\xff")
        d = proto.decode("CommonGetVersionRspData", b)
        self.assertEqual(d["_unknown"], {99: [{"varint": 5}], 98: [{"bytes": "ff"}]})
        self.assertEqual(proto.decode("CommonGetVersionRspData", proto.encode("CommonGetVersionRspData", d)), d)
        # wrong wire type for a known tag is not silently coerced
        self.assertEqual(proto.decode("WireHeader", fl(1, b"x")), {"_unknown": {1: [{"bytes": "78"}]}})

    def test_schemaless_commands(self):
        c = proto.command("pnl/mode_ctrl")          # still no message (kept unsendable by name on purpose)
        self.assertIsNone(c["req_data"])
        b = proto.wrap_req("pnl/mode_ctrl", 3, {1: 2, 2: b"ab"})
        self.assertEqual(b, wrapped(3, fv(1, 2) + fl(2, b"ab")))
        seq, d = proto.unwrap_rsp("pnl/mode_ctrl", wrapped(4, fv(1, 0)))
        self.assertEqual((seq, d), (4, {1: 0}))

    def test_defaults(self):
        d = proto.decode("CameraPreRecordGetRspData", fv(4, 30), defaults=True)
        self.assertEqual(d, {"retCode": 0, "enabled": 0, "durationS": 30})


class TopicMapping(unittest.TestCase):
    def test_commands(self):
        cmds = REG["commands"]
        self.assertEqual(len(cmds), 81)                     # 79 plain + 2 flagged one-way app->dev ops
        self.assertEqual(sorted(k for k, c in cmds.items() if c["flag"]), ["led/ctrl_oneway",
                                                                           "md_gateway/mqtt_endpoint_update"])
        c = cmds["common/get_version"]
        self.assertEqual((c["req_topic"], c["rsp_topic"], c["timeout_ms"]),
                         ("app/cmd/common/get_version_req", "device/cmd/common/get_version_rsp", 5000))
        self.assertEqual((c["req"], c["req_data"], c["rsp"], c["rsp_data"]),
                         ("CommonGetVersionReq", "CommonGetVersionReqData", "CommonGetVersionRsp",
                          "CommonGetVersionRspData"))
        self.assertEqual(cmds["security/device_activation_state"]["rsp_data"],
                         "DeviceSecurityDeviceActivationStateRspData")
        self.assertEqual(cmds["camera/capture_controls_set"]["req"], "CaptureControlsSetReq")
        self.assertEqual(cmds["camera/relative_trajectory_replay"]["req"], "CameraRelativeTrajectoryReplayCmd")
        self.assertEqual(cmds["tracking/ctrl"]["rsp"], "TrackingCtrlCmdAck")
        self.assertEqual(cmds["mission/request"]["rsp"], "MissionRequestAck")
        for k, ms in (("camera/record", 80000), ("system/factory_reset", 60000), ("nm/wifi_scan", 15000),
                      ("nm/wifi_provision_commit", 1000), ("common/accessory_deactivate", 35000)):
            self.assertEqual(cmds[k]["timeout_ms"], ms, k)
        for k, c in cmds.items():                          # data = field 2 of the wrapper, by construction
            for w, d in (("req", "req_data"), ("rsp", "rsp_data")):
                if c[w]:
                    self.assertEqual(c[d], c[w] + "Data", k)
        unresolved = sorted(k for k, c in cmds.items() if not c["req"])
        self.assertEqual(unresolved, [
            "audio/play_file", "camera/config_switch", "common/accessory_deactivate", "led/ctrl_oneway",
            "md_gateway/mqtt_endpoint_update", "nm/wifi_switch_to_station", "nm/wifi_switch_to_station_result",
            "pnl/mode_ctrl", "pnl/mode_query", "real_rl/control_request", "security/device_deactivate",
            "security/e2e_provision", "test/result", "tracking/model_switch", "vt/reset_conn"])

    def test_streams(self):
        s = REG["streams"]
        self.assertEqual(len(s), 31)
        self.assertTrue(all(x["live"] for x in s.values()))
        self.assertEqual([k for k, x in s.items() if not x["message"]], ["status/real_rl/status"])
        self.assertEqual((s["status/robot/status"]["message"], s["status/robot/status"]["data"]),
                         ("RobotStatus", "RobotStatusData"))
        self.assertEqual(s["status/camera/capture_controls"]["data"], "CaptureControlsStatusData")
        self.assertEqual(s["data/tracking/target_data"]["data"], "TrackingTargetDataData")
        info, seq, d = proto.unwrap_topic("device/status/audio/status", wrapped(2, b""))
        self.assertEqual((info["data"], seq, d), ("AudioStatusData", 2, {}))

    def test_device_requests(self):
        d = REG["device_requests"]
        self.assertEqual(d["hms/action_request"]["reply_command"], "hms/action_response")
        self.assertEqual(d["vt/disconn_req"]["reply_topic"], "app/cmd/vt/disconn_rsp")
        self.assertEqual(proto.topic_info("device/cmd/hms/action_request")["data"], "HmsActionRequestData")


def _have_extractor_deps():
    try:
        import capstone  # noqa: F401
        import numpy  # noqa: F401
    except Exception:
        return False
    return os.path.exists(os.path.join(ROOT, "re_work/artifacts/apk/libapp.so"))


@unittest.skipUnless(_have_extractor_deps(), "capstone/numpy or the app artifacts are not available")
class Reproducible(unittest.TestCase):
    def test_extractor_reproduces_registry_messages(self):
        spec = importlib.util.spec_from_file_location("extract_schema", os.path.join(GATEWAY, "tools", "extract_schema.py"))
        es = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(es)
        msgs, _, _, problems = es.extract_messages(es.Binary(), es.load_pool())
        self.assertEqual(problems, [])
        strip = lambda m: {n: [{k: f[k] for k in ("tag", "name", "type", "repeated", "message")} for f in x["fields"]]
                           for n, x in m.items()}
        self.assertEqual(strip(msgs), strip(REG["messages"]))


if __name__ == "__main__":
    unittest.main()



class FirmwareSupplement(unittest.TestCase):
    """schema/registry_fw.json fills safe routes the app has no message for (ROUTES_GAP.md §5.1)."""

    def test_merged_registry_encodes_the_fixed_commands(self):
        merged = proto.load_registry()
        for path in ("camera/config_switch", "tracking/model_switch", "audio/play_file", "pnl/mode_query",
                     "led/ctrl_oneway"):
            self.assertTrue(merged["commands"][path]["req_data"], path)
        for path in ("security/device_deactivate", "security/e2e_provision", "vt/reset_conn",
                     "nm/wifi_switch_to_station", "md_gateway/mqtt_endpoint_update", "real_rl/control",
                     "pnl/mode_ctrl", "common/accessory_deactivate"):
            self.assertFalse((merged["commands"].get(path) or {}).get("req_data"), path)   # stay unsendable
        from beni import codec
        self.assertEqual(codec.encode_request("camera/config_switch", {"profileId": 17}, None), b"\x08\x11")
        self.assertEqual(codec.encode_request("tracking/model_switch", {"targetType": 1}, None).hex(), "0801100018002000")
