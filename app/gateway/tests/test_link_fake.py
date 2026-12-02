"""Integration: the real BeniLink (asyncio, UDP) against the offline FakeBeni from the transport core."""
import asyncio
import json
import os
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from beni.link import BeniLink, LinkConfig
from beni.transport import core as tc


def _raw(k):
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


class _FakeServer(asyncio.DatagramProtocol):
    def __init__(self, dev_priv, app_pub, pair_id):
        self.addr = None
        self.transport = None
        self.dev = tc.FakeBeni(self._send, dev_priv, app_pub, pair_id)

    def connection_made(self, transport):
        self.transport = transport

    def _send(self, d):
        if self.addr and self.transport:
            self.transport.sendto(d, self.addr)

    def datagram_received(self, data, addr):
        self.addr = addr
        self.dev.on_dgram(data)


async def _scenario():
    app_id, dev_id, pair_id = X25519PrivateKey.generate(), X25519PrivateKey.generate(), os.urandom(16)
    loop = asyncio.get_running_loop()
    tr, srv = await loop.create_datagram_endpoint(lambda: _FakeServer(dev_id, _raw(app_id), pair_id),
                                                  local_addr=("127.0.0.1", 0))
    port = tr.get_extra_info("sockname")[1]

    async def ticker():
        while True:
            srv.dev.ucp.tick()
            await asyncio.sleep(0.02)

    tick_task = loop.create_task(ticker())
    with tempfile.TemporaryDirectory() as td:
        pf = os.path.join(td, "pair.json")
        priv = app_id.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                    serialization.NoEncryption())
        json.dump({"identity_priv": priv.hex(), "pair_id": pair_id.hex(), "device_pub": _raw(dev_id).hex()}, open(pf, "w"))
        events = []
        link = BeniLink(LinkConfig(hosts=["127.0.0.1"], port=port, pair_file=pf, data_dir=td),
                        lambda ch, d: events.append(ch))
        link.start()
        for _ in range(200):
            if link.state == "ready":
                break
            await asyncio.sleep(0.05)
        assert link.state == "ready", (link.state, link.error)
        uuid = os.urandom(16)
        data = tc.nm_wifi_connect_data(b"JMUK", b"correct horse", tc.SECURITY["wpa2"], uuid)
        topic, plain, latency = await link.request("nm/wifi_connect", data)
        assert topic == "device/cmd/nm/wifi_connect_rsp"
        seq, d = tc.parse_rsp(plain)
        assert d.get(1) == 0, d                     # result ok
        st = link.status()
        assert st["state"] == "ready" and st["secure"]["sid"] and st["ucp"]["rx_dgrams"] > 0
        assert any(m["dir"] == "tx" and m["topic"].endswith("wifi_connect_req") for m in link.messages)
        assert "link" in events
        await link.stop()
    tick_task.cancel()
    tr.close()


def test_link_against_fake_beni():
    asyncio.run(asyncio.wait_for(_scenario(), 30))


def test_identity_falls_back_to_the_pairing_a_phone_shared():
    from types import SimpleNamespace
    ident = {"identity_priv": "11" * 32, "pair_id": "22" * 16, "device_pub": "33" * 32}
    with tempfile.TemporaryDirectory() as td:
        fake = SimpleNamespace(cfg=SimpleNamespace(pair_file=os.path.join(td, "missing.json"), data_dir=td))
        try:
            BeniLink._load_identity(fake)
            raise AssertionError("expected 'not paired' with neither file")
        except RuntimeError as e:
            assert "not paired" in str(e)
        with open(os.path.join(td, "onboard.json"), "w") as f:
            json.dump({"identity": ident, "ap": {"ssid": "Beni-XXXXXX", "password": "x" * 8}}, f)
        _, pair_id, dev_pub = BeniLink._load_identity(fake)
        assert pair_id == bytes.fromhex(ident["pair_id"]) and dev_pub == bytes.fromhex(ident["device_pub"])
        with open(fake.cfg.pair_file, "w") as f:                     # the pair file wins when present
            json.dump(dict(ident, pair_id="44" * 16), f)
        assert BeniLink._load_identity(fake)[1] == bytes.fromhex("44" * 16)
