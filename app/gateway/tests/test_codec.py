

def test_reserved_fields_are_always_written():
    """Live 2026-11-17: Beni drops tracking/ctrl and tracking/param_query when reserved fields are left out,
    and acks the same request with them written as zero. These bytes are the ones Beni acked."""
    from beni import codec
    ctrl = codec.encode_request("tracking/ctrl", {"selectedId": 123, "startTracking": 0, "selectedPosX": 0.0,
                                                  "selectedPosY": 0.0, "requestMode": 0}, None)
    assert ctrl.hex() == "087b10001d0000000025000000002800300038004000"
    assert codec.encode_request("tracking/param_query", {"paramId": 2}, None).hex() == "08021203000000"
    assert codec.encode_request("tracking/algo_switch", {"modelVersion": 1}, None).hex() == "0801100018002000"
    assert codec.encode_request("mic/saved_list", {}, None).hex() == "0800"           # only reserved fields
    assert codec.encode_request("parameter/query", {"modeType": 1, "paramId": 1}, None).hex().endswith("1a020000")
    # a real field the caller left out is NOT zero-filled, and an explicit reserved value is kept
    assert codec.encode_request("parameter/update", {"modeType": 1, "paramId": 5, "paramValue": 2.0, "reserved": "0101"}, None).hex().endswith("22020101")
