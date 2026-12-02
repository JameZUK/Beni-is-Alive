"""Fields Beni's bridge converter takes only at an exact length or presence (codec._EXACT_LEN, _MUST_SEND)."""
from beni import codec, proto


def test_fixed_length_bytes_are_padded_or_cut():
    d = proto.decode("CommonPingReqData", codec.encode_request("common/ping", {"pingData": b"beni-local".hex()}, None))
    assert bytes.fromhex(d["pingData"]) == b"beni-local".ljust(16, b"\0")
    d = proto.decode("HmsActionResponseData", codec.encode_request(
        "hms/action_response", {"commandId": 1, "actionId": 2, "resultCode": 0, "dispatcherInstanceId": 3,
                                "deliveryStoreId": "ab" * 20}, None))
    assert d["deliveryStoreId"] == "ab" * 16


def test_ota_control_always_carries_its_version_fields():
    b = codec.encode_request("ota/upgrade_control", {"controlCmd": 127}, None)
    assert b == bytes.fromhex("087f100018002000")          # control 0x7f, version_field1/2 = 0, reserved = 0
