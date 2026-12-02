import asyncio
from types import SimpleNamespace as NS

from beni import faults as F


def test_explain_known_and_unknown_codes():
    e = F.explain(0xF0010005, 2)
    assert e["title"] == "Battery under 25 %" and "jump" in e["detail"] and e["module"] == "system"
    u = F.explain(0xF0050009)
    assert u["code"] == "0xF0050009" and u["module"] == "mobile data" and "0xF0050009" in u["detail"]


def test_severity_map_matches_the_sdk():
    # Mondo SDK: 0 info, 1 warning, 2 error, 3 fatal (we used to be off by one)
    assert [F.explain(0xF0010005, s)["severity"] for s in (0, 1, 2, 3)] == ["info", "warning", "error", "fatal"]


def test_sdk_corrected_fault_labels():
    assert F.explain(0xF0010008)["title"] == "SD card removed"          # was "SD card problem"
    assert "Flip" in F.explain(0xF0030403)["title"]                     # was "Slippery or rough ground"
    assert F.explain(0xF0030402)["title"] and F.explain(0xF0030301)["title"]   # added from the SDK table


def test_snapshot_is_the_truth_and_events_trigger_a_query():
    sent = []

    class Link:
        async def request(self, path, data, timeout_ms=None):
            sent.append(path)
            return "", b"", 1.0

    f = F.Faults(Link())
    f.on_snapshot({"faultCodes": [0xF0010004, 0xF0031005], "severities": [3, 4]})
    assert [x["title"] for x in f.active] == ["Charging by cable", "Not activated"]
    assert "won't stand" in f.summary()

    async def run():
        f.on_event({"faultCode": 0xF0010004, "kind": 2})
        f.on_event({"faultCode": 0xF0010004, "kind": 2})   # coalesced while a query is pending
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert sent == ["status/hms/query_active"]
    f.on_snapshot({"faultCodes": []})
    assert f.active == [] and f.summary() == "no active faults"


def test_disconn_req_is_answered_with_retcode_0():
    from beni import codec, link as L
    from beni.transport import core as tc
    out = []
    lk = L.BeniLink.__new__(L.BeniLink) if hasattr(L, "BeniLink") else None
    if lk is None:
        cls = next(v for v in vars(L).values() if isinstance(v, type) and hasattr(v, "_reply_disconn"))
        lk = cls.__new__(cls)
    lk.core = NS(put_plain=lambda topic, plain: out.append((topic, plain)))
    lk._event = lambda *a: None
    lk._reply_disconn(tc.wrap_req(77, b""))
    topic, plain = out[0]
    seq, data = codec.unwrap(plain)
    assert topic == "app/cmd/vt/disconn_rsp" and seq == 77 and data == codec.encode_request("vt/disconn_rsp", {"retCode": 0}, None)



def test_split_codes_and_events_as_fallback():
    assert F.full_code(0xF008, 3) == 0xF0080003 and F.full_code(None, 0xF0010005) == 0xF0010005

    class Link:
        async def request(self, path, data, timeout_ms=None):
            return "", b"", 1.0

    f = F.Faults(Link())

    async def run():
        f.on_event({"moduleId": 0xF001, "faultCode": 5, "kind": 0, "severity": 2, "instanceId": 0})
        assert [x["title"] for x in f.active] == ["Battery under 25 %"]
        f.on_event({"moduleId": 0xF008, "faultCode": 3, "kind": 2, "severity": 0, "instanceId": 0})  # a clear
        assert [x["title"] for x in f.active] == ["Battery under 25 %"]
        f.on_event({"moduleId": 0xF001, "faultCode": 5, "kind": 2, "severity": 0, "instanceId": 0})
        assert f.active == []
        await asyncio.sleep(0.02)

    asyncio.run(run())
    f.on_snapshot({"moduleIds": [0xF001], "faultCodes": [4], "severities": [3], "instanceIds": [0]})
    assert [x["code"] for x in f.active] == ["0xF0010004"]



def test_reset_drops_faults_from_the_previous_session():
    f = F.Faults(NS(request=None))
    f._events[(0xF0010009, 0)] = F.explain(0xF0010009)
    f.active = list(f._events.values())
    f.reset()
    assert f.active == [] and f._events == {}


def test_beni_s_refusal_prompts_are_kept_for_the_app_and_the_brain():
    from types import SimpleNamespace as NS
    from beni import faults as F
    f = F.Faults(NS())
    p = f.on_action_request({"commandId": 5, "sourceFaultCode": 0xF0080002, "actionId": 2})
    assert p["action"] == "unavailable" and p["title"] == "Too dark"
    assert f.status()["prompts"][0]["code"] == "0xF0080002"
    assert "Beni just refused something: Too dark" in f.summary()
    f.prompts[0]["ts"] -= F.PROMPT_KEEP_MS + 1          # a minute later it's gone
    assert f.status()["prompts"] == [] and f.summary() == "no active faults"


def test_drive_blocked_while_an_upgrade_fault_is_active():
    f = F.Faults(NS())
    assert f.drive_block() is None
    f.active = [F.explain(F.UPGRADE, 1)]
    assert "update is in progress" in f.drive_block()


def test_compat_version_unpacks_the_packed_byte():
    from beni import device as D
    assert D._compat(0x21, 0) == "2.1"          # hi nibble major, lo nibble minor
    assert D._compat(0x01, 3) == "0.1.3" and D._compat(None, 0) is None
