import json

from beni.analytics import AnalyticsLog


def _ev(did, name="MD_Sampling", attrs=None):
    raw = json.dumps(attrs or {"max_speed": 2.0, "env_illuminance": 139.0}).encode()
    return {"deliveryId": did, "occurredAtMs": 1794844597814, "eventId": name.encode().hex() + "00" * 8,
            "producer": b"md_function_v2".hex(), "count": 1, "attributesJsonLen": len(raw),
            "attributesJson": (raw + b"\x00" * 10).hex()}


def test_records_decodes_and_dedupes(tmp_path):
    log = AnalyticsLog(str(tmp_path))
    e = log.record(_ev("ab" * 16))
    assert e["event"] == "MD_Sampling" and e["attributes"]["env_illuminance"] == 139.0
    assert log.record(_ev("ab" * 16)) is None                    # re-offered: deduped
    log.record(_ev("cd" * 16, "hms_fault_assert", {"fault_code": 1}))
    q = log.query()
    assert q["total_unique"] == 2 and q["offers_seen"] == 3 and q["events"][0]["event"] == "hms_fault_assert"
    again = AnalyticsLog(str(tmp_path))                          # persisted + reloaded
    assert again.query()["total_unique"] == 2 and again.record(_ev("ab" * 16)) is None


def test_events_are_acknowledged_in_batches(tmp_path):
    from beni import analytics as A
    log = A.AnalyticsLog(str(tmp_path))
    for i in range(20):
        log.record({"deliveryId": "%032x" % i, "eventId": b"MD_Sampling".hex()})
    log.record({"deliveryId": "%032x" % 3})          # a re-offer: no new entry, no second ack queued
    r = log.take_receipt()
    assert r["acceptedCount"] == A.ACK_MAX == 5 and r["acceptedDeliveryIds"][0] == {"deliveryId": "%032x" % 0}
    counts = []
    while (r := log.take_receipt()) is not None:
        counts.append(r["acceptedCount"])
    assert counts == [5, 5, 5]                        # Beni's receipt holds at most 5 ids
    log.record({"deliveryId": "%032x" % 3})          # re-offered after its receipt: acknowledge again
    assert log.take_receipt()["acceptedCount"] == 1
