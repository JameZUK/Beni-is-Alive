"""UCP media delivery keeps the raw flags (MORE bit) and no longer drops unreliable media."""
from beni.transport import core as tc


def _seg(body, flags, sn, una=0):
    return tc.ucp_segment(body, flags=flags, sn=sn, una=una, ts=0)


def test_media_flags_reliable_out_of_order_and_unreliable():
    got = []
    ep = tc.UcpEndpoint(lambda d: None, lambda b: None)
    ep.on_media = lambda sub, body, flags: got.append((sub, body, flags))
    ep.connected = True
    # video AU split in two reliable segments: 0x07 (MORE) then 0x05 (last); delivered out of order
    ep.on_dgram(_seg(b"\x00\x00\x00\x01B", 0x05, sn=1))      # held: sn 0 still missing
    assert got == []
    ep.on_dgram(_seg(b"\x00\x00\x00\x01A", 0x07, sn=0))
    assert got == [(1, b"\x00\x00\x00\x01A", 0x07), (1, b"\x00\x00\x00\x01B", 0x05)]
    # unreliable audio on substream 2 (flags 0x08): used to be silently dropped
    ep.on_dgram(_seg(b"opus-packet", 0x08, sn=0))
    assert got[-1] == (2, b"opus-packet", 0x08)
    # zenoh (substream 3) still goes to the stream callback, not to media
    n = len(got)
    ep.on_dgram(_seg(b"\xa5\x00\x00\x00\x01", 0x0D, sn=2))
    assert len(got) == n
