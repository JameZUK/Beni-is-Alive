"""SimLink — a stand-in for Beni with BeniLink's interface, so the PWA is fully usable offline.

Read commands with a captured live reply (sim_data.json, recorded from the real Beni 2026-11-16)
answer with exactly those bytes; other commands answer {result: 0}. Streams tick with plausible,
NAMED values (we don't know every real layout yet) and are marked `_sim: true`.
"""
from __future__ import annotations

import asyncio
import collections
import json
import math
import os
import random
import re
import time

from beni import catalog, pbgeneric
from beni.link import StreamState, now_ms

HERE = os.path.dirname(os.path.abspath(__file__))
_HEX = re.compile(r"^(?:[0-9a-f]{2})+$")


def _tagdict(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if isinstance(v, str) and _HEX.match(v):
            out[k] = "hex:" + v
        else:
            out[k] = v
    return out


class SimLink:
    mode = "sim"

    def __init__(self, publish, sn: str = "RAARDXXXXXXXXXXX"):
        self.publish, self.sn = publish, sn
        self.state, self.since, self.error = "disconnected", now_ms(), None
        self.target = {"host": "sim", "ip": "127.0.0.1", "port": 9007}
        self.streams = {s["key"]: StreamState(s["key"], s["topic"], s["message"]) for s in catalog.streams()}
        self.messages: collections.deque = collections.deque(maxlen=2000)
        self.events: collections.deque = collections.deque(maxlen=1000)
        self.device: dict = {"raw": {}}
        with open(os.path.join(HERE, "sim_data.json")) as f:
            self.replies = json.load(f)["replies"]
        self._task = None
        self._seq = 0
        self._t0 = time.monotonic()
        self._established_at = None
        self._sim = {"battery": 83.0, "recording": False, "tracking": False, "rec_started": None,
                     "storage_free_mb": 52_340, "mode_id": 5, "pre_record_s": 30}
        from beni.drive import DriveController
        self.drive = DriveController()          # same safety logic; frames go nowhere in the simulator
        from beni.senses import Senses
        self.senses = Senses(self)               # gestures and touches: the Test buttons work offline
        from beni.faults import Faults
        self.faults = Faults(self)               # none ever arrive, but /api/faults answers (the app polls it)
        self.senses.listeners.append(lambda ev: self.publish("senses", Senses.public(ev)))

    # lifecycle ---------------------------------------------------------------
    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._run(), name="beni-sim")

    async def stop(self):
        if self._task:
            self._task.cancel()

    async def reconnect(self):
        self._set_state("connecting")
        await asyncio.sleep(0.5)
        self._set_state("ready")

    def _set_state(self, st, error=None):
        self.state, self.since, self.error = st, now_ms(), error
        if st == "ready":
            self._established_at = now_ms()
        self._event("info", "link", "state -> %s (simulator)" % st)
        self.publish("link", self.status())

    def _event(self, level, source, message, data=None):
        e = {"ts": now_ms(), "level": level, "source": source, "message": message, "data": data}
        self.events.append(e)
        self.publish("events", e)

    async def _run(self):
        self._set_state("connecting"); await asyncio.sleep(0.3)
        self._set_state("handshake"); await asyncio.sleep(0.3)
        self._set_state("ready")
        await self._probe_device()
        tick = 0
        while True:
            await asyncio.sleep(1.0)
            tick += 1
            self._tick_streams(tick)
            self.publish("link", self.status())

    # streams -----------------------------------------------------------------
    def _put_stream(self, key, value):
        """Encode `value` with Beni's real stream message (registry), wrap it like Beni does
        ({1 header, 2 data}) and decode it through the same codec path as live data."""
        st = self.streams.get(key)
        if st is None:
            return
        from beni import codec
        plain = None
        meta = next((s for s in catalog.streams() if s["key"] == key), {})
        if codec.have_schema() and meta.get("data"):
            try:
                body = codec._proto.encode(meta["data"], value, strict=False)
                plain = (pbgeneric.encode_tagdict({"1": {"1": st.count + 1}}) + pbgeneric._key(2, 2) +
                         pbgeneric.enc_varint(len(body)) + body)
            except Exception:  # noqa: BLE001
                plain = None
        if plain is not None:
            decoded = codec.decode_stream(st.topic, plain)
        else:
            decoded, plain = dict(value), pbgeneric.encode_tagdict({"1": st.count})
        decoded["_sim"] = True
        st.value, st.ts, st.count = decoded, now_ms(), st.count + 1
        st._times.append(st.ts)
        self.publish("state", {"key": key, "data": st.as_dict()})
        m = {"ts": st.ts, "dir": "rx", "topic": st.topic, "kind": "sealed", "seq": None, "decoded": decoded,
             "raw_hex": plain.hex(), "size": len(plain)}
        self.messages.append(m); self.publish("messages", m)

    def _tick_streams(self, tick):
        """Field names are Beni's real ones (schema registry); values are plausible, not measured."""
        s = self._sim
        s["battery"] = max(0.0, s["battery"] - (0.02 if not s["recording"] else 0.08))
        t = time.monotonic() - self._t0
        rec = s["recording"]
        modes = {5: (3840, 2160, 60), 2: (3840, 2160, 30), 45: (2880, 1620, 60), 8: (2880, 1620, 30),
                 24: (1620, 2880, 60), 21: (1620, 2880, 30), 17: (1920, 1080, 60), 14: (1920, 1080, 30)}
        w, h, fps = modes.get(s["mode_id"], (3840, 2160, 60))
        self._put_stream("status/pmu/osd_status", {"soc": int(s["battery"]), "powerBits": 0, "abnormalFlags": 0})
        self._put_stream("status/robot/status", {
            "robotState": 2 if s["tracking"] else 1, "velocity": int(20 * math.sin(t / 4)) if s["tracking"] else 0,
            "tripOdomDis": round(t * 0.01, 2), "obstacleDis": 0, "pitchAngle": 0,
            "gimbalAngle": int(5 * math.sin(t / 6)), "rollAngle": 0, "height": 16, "sportMode": 0,
            "abnormalFlags": 0, "sessionOdomDis": round(t * 0.01, 2)})
        self._put_stream("status/camera/status", {
            "recState": 1 if rec else 0, "curRecWidth": w, "curRecHeight": h, "curRecBitrate": 80_000 if rec else 0,
            "curSnapWidth": w, "curSnapHeight": h, "cameraWidth": w, "cameraHeight": h, "recFrameRate": fps,
            "vtWidth": 1280, "vtHeight": 720, "vtFrameRate": 30, "vtBitrate": 9800, "eisStatus": 1})
        if tick % 5 == 0:
            self._put_stream("status/storage/status", {
                "internalUsedSpace": 9_800, "internalTotalSpace": 28_000,
                "sdUsedSpace": 121_800 - s["storage_free_mb"], "sdTotalSpace": 121_800, "storageType": 1,
                "sdStatus": 1, "sdTransferSpeed": 90, "sdFsType": 2, "internalThresholdAlert": 0,
                "sdThresholdAlert": 0, "internalExportedToHost": 0, "msdActive": 0, "recordingMinFreeSpaceMb": 500})
            self._put_stream("status/tracking/status", {
                "status": 1 if s["tracking"] else 0, "trackingId": 1 if s["tracking"] else 0, "targetType": 1,
                "horizontalDis": 180, "horizontalSpeed": 0, "uwbFollowEnabled": 0})
            self._put_stream("status/rc/fsm_state", {"timestampMs": int(t * 1000) & 0xFFFFFFFF, "prevState": 1,
                                                     "prevSub": 0, "keyId": 0, "eventType": 0, "nextState": 1, "nextSub": 0})
        if s["tracking"]:
            x = 0.5 + 0.2 * math.sin(t / 3)
            self._put_stream("data/tracking/target_data", {"targetCount": 1, "targets": [
                {"id": 1, "centerPosX": round(x, 3), "centerPosY": 0.45, "width": 0.18, "height": 0.42, "targetState": 1}]})
        if rec:
            s["storage_free_mb"] = max(0, s["storage_free_mb"] - 7)
        self._put_stream("data/vt/perf_data", {
            "ucpConn": 1, "wifiConn": 1, "rssi": -52 + random.randint(-3, 3), "resv": 0, "txBitrate": 12,
            "rxBitrate": 9800 + random.randint(-400, 400), "txThroughput": 12, "rxThroughput": 9700,
            "videoDelay": 80 + random.randint(-10, 10), "hbPs": 50, "fps": 30, "videoTransMode": 0})

    # rpc ---------------------------------------------------------------------
    async def request(self, path, data: bytes, timeout_ms=None):
        if self.state != "ready":
            raise ConnectionError("link not ready (%s)" % self.state)
        self._seq += 1
        seq = self._seq
        cmd = catalog.command(path) or {}
        req_topic = cmd.get("req_topic") or "app/cmd/%s_req" % path
        plain_req = pbgeneric.encode_tagdict({"1": {"1": seq}}) + (pbgeneric._key(2, 2) + pbgeneric.enc_varint(len(data)) + data)
        m = {"ts": now_ms(), "dir": "tx", "topic": req_topic, "kind": "sealed", "seq": seq, "decoded": None,
             "raw_hex": plain_req.hex(), "size": len(plain_req)}
        self.messages.append(m); self.publish("messages", m)
        await asyncio.sleep(0.03 + random.random() * 0.05)
        req = self._decode_req(cmd, data)
        self._apply_side_effects(path, req)
        if path in self.replies:                         # real bytes Beni returned 2026-11-16
            fields = self.replies[path]
            body = pbgeneric.encode_tagdict(_tagdict(fields))
        else:
            fields, body = self._plausible_reply(path, cmd, req)
        plain = pbgeneric.encode_tagdict({"1": {"1": seq}}) + pbgeneric._key(2, 2) + pbgeneric.enc_varint(len(body)) + body
        rsp_topic = cmd.get("rsp_topic") or "device/cmd/%s_rsp" % path
        m = {"ts": now_ms(), "dir": "rx", "topic": rsp_topic, "kind": "sealed", "seq": seq, "decoded": fields,
             "raw_hex": plain.hex(), "size": len(plain)}
        self.messages.append(m); self.publish("messages", m)
        return rsp_topic, plain, 40.0

    @staticmethod
    def _decode_req(cmd, data: bytes) -> dict:
        from beni import codec
        if data and codec.have_schema() and cmd.get("req_message"):
            try:
                return codec._proto.decode(cmd["req_message"], data)
            except Exception:  # noqa: BLE001
                pass
        return {}

    def _plausible_reply(self, path, cmd, req):
        """Reply shaped like Beni's: echo shared fields, success codes, record state per semantics."""
        from beni import codec
        msg = cmd.get("rsp_message")
        if not (msg and codec.have_schema()):
            return {"1": 0}, pbgeneric.encode_tagdict({"1": 0})
        names = {f["name"] for f in (cmd.get("rsp_fields") or [])}
        vals = {k: v for k, v in req.items() if k in names}
        for code in ("retCode", "result", "errorCode", "returnCode"):
            if code in names:
                vals[code] = 0
        if path == "camera/record" and "state" in names:
            vals["state"] = 2 if req.get("action") == 1 else 0
        try:
            return vals, codec._proto.encode(msg, vals, strict=False)
        except Exception:  # noqa: BLE001
            return {"1": 0}, pbgeneric.encode_tagdict({"1": 0})

    def _apply_side_effects(self, path, req=None):
        s, req = self._sim, req or {}
        if path == "camera/record":
            s["recording"] = req.get("action", 1 if not s["recording"] else 2) == 1
            s["rec_started"] = time.time() if s["recording"] else None
            self._event("info", "sim", "recording %s" % ("started" if s["recording"] else "stopped"))
        elif path == "tracking/ctrl":
            s["tracking"] = bool(req.get("startTracking", 0 if s["tracking"] else 1))
            self._event("info", "sim", "tracking %s" % ("on" if s["tracking"] else "off"))

    async def _probe_device(self):
        from beni import codec, device as dev
        raw = {}
        for p in dev.PROBES:
            _, plain, _ = await self.request(p, b"")
            raw[p] = codec.decode_reply(p, plain)
        self.device = dev.build(raw, self.target, self.sn)
        self.device["name"] = "BeniJameZ (simulated)"
        self.publish("device", self.device)

    # status ------------------------------------------------------------------
    def status(self):
        up = self.state == "ready"
        return {"state": self.state, "since": self.since, "target": self.target, "error": self.error,
                "ucp": {"rx_dgrams": int((time.monotonic() - self._t0) * 900) if up else 0, "rx_segs": 0,
                        "in_order": 0, "held": 0, "dup": 0, "tx_acks": 0, "rexmit": 0, "rcv_nxt": 0, "peer_una": 0,
                        "rx_kbps": 9800.0 if up else 0.0, "tx_kbps": 12.0 if up else 0.0, "video_kbps": 9750.0 if up else 0.0},
                "zenoh": {"keyexprs": 99 if up else 0, "lease_ms": 10000, "zid": "sim"},
                "secure": {"sid": "53494d53494d5349" if up else None, "seq_tx": self._seq, "seq_rx": self._seq,
                           "established_at": self._established_at, "rekeys": 0}}

    def state_snapshot(self):
        return {k: s.as_dict() for k, s in self.streams.items()}

    def start_media_capture(self, seconds):
        raise RuntimeError("media capture is not available in simulator mode")

    async def snapshot(self, width=1280, mode="latest"):
        from beni.snapshot import test_pattern
        return await test_pattern(width)

    def video_status(self):
        return {"live": False, "sim": True, "gop_frames": 0, "aus": 0, "keyframes": 0}
