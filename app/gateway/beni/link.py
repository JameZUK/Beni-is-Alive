"""BeniLink — one long-lived encrypted session to Beni over UDP 9007, driven by asyncio.

Wraps the live-verified session core (beni.transport.core.AppCore: UCP with 0xae+BAK acks, MZU,
zenoh-pico codec, secure ch=2 HELLO with the persisted BLE pairing) and adds: reconnect with
backoff, request futures, stream state, a message ring buffer, rate counters, media capture.
"""
from __future__ import annotations

import asyncio
import collections
import json
import math
import os
import socket
import struct
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from beni import catalog, codec, media, netbind, sfx
from beni.transport import core as tc

now_ms = lambda: int(time.time() * 1000)


# Commands the catalogue gives a reply topic for but Beni never answers (live 2026-11-17: tracking/algo_switch
# went out correctly framed on app/cmd/tracking/algo_switch_cmd, 0 replies in many tries). Sent one-way and
# reported as unconfirmed instead of a 5 s "no reply" failure.
# Commands Beni acts on but never answers. Empty again: tracking/ctrl and tracking/algo_switch only looked
# one-way because their reserved fields were left out and Beni dropped them (codec.encode_request now fills them).
# How a one-way command is wrapped (default: WireHeader with a seqNum, like requests). camera/unified only works
# with no header at all (live 2026-11-18: with one, zoom and record profile were silently ignored; without, both
# applied), as led/ctrl_oneway (beni/eyes.py).
# The three below were sent in both forms until 2026-11-20. Emulating Beni's protobuf -> IDL converter
# (re_work/scratch-scripts/fw_net/vt_codec_emu.py) shows each decodes only without the header. With one,
# md_videotrans logged "transport.failed stage=inbound.decode error=-72" for every analytics receipt,
# several times a minute.
ONEWAY_ENVELOPE: dict[str, str] = {"camera/unified": "none", "camera/config_switch": "none",
                                    "game/player_input": "none", "gateway/analytics_event_receipt": "none",
                                    "snapback/capture_control": "none",
                                    # also header-less only (emulated 2026-11-20): with one, -72 at inbound.decode
                                    "status/hms/query_active": "none", "hms/action_response": "none"}
NO_ACK: set[str] = set()
RETRY_FIRST_S = 4.0       # > Beni's 3.5 s peer-silence timeout
MAX_CAPTURE_S = 600       # /api/debug/media_capture: at most 10 min
CLOCK_FIX_S = 5.0         # only set Beni's clock when it is further off than this (a jump upsets its avoidance)
CLOCK_READ_S = 3.0        # ... as read from the black box within this long (else corrected, as before)
HELLO_EVERY_S = 120.0     # the connect hello at most this often
HELLO_SOUNDS = ("/md/etc/auth_comm_trill.wav",                      # Beni's own "link established" trill
                "/md/etc/motion_audio_resource/cheerful_scan_trill.wav")
MAX_CAPTURE_BYTES = 512 * 1024 * 1024   # ... and 512 MB


@dataclass
class LinkConfig:
    hosts: list[str]                     # tried in order: DNS name(s), then IP
    port: int = 9007
    pair_file: str = os.path.expanduser("~/.config/beni-gateway/pair.json")
    data_dir: str = os.path.expanduser("~/.local/share/beni-gateway")
    handshake_timeout_s: float = 20.0
    rx_silence_s: float = 5.0            # Beni's zenoh lease is 10 s; we reconnect well before
    tick_s: float = 0.02


@dataclass
class StreamState:
    key: str
    topic: str
    message: str | None = None
    value: Any = None
    ts: int = 0
    count: int = 0
    _times: collections.deque = field(default_factory=lambda: collections.deque(maxlen=20))

    def as_dict(self) -> dict:
        rate = 0.0
        if len(self._times) >= 2:
            span = (self._times[-1] - self._times[0]) / 1000
            rate = round((len(self._times) - 1) / span, 2) if span > 0 else 0.0
        return {"key": self.key, "topic": self.topic, "message": self.message, "value": self.value,
                "ts": self.ts, "count": self.count, "rate_hz": rate}


class _Proto(asyncio.DatagramProtocol):
    def __init__(self, link: "BeniLink"):
        self.link = link

    def datagram_received(self, data, addr):
        self.link._on_datagram(data)

    def error_received(self, exc):
        self.link._event("warn", "udp", "socket error: %r" % exc)


class BeniLink:
    mode = "live"

    def __init__(self, cfg: LinkConfig, publish: Callable[[str, dict], None]):
        self.cfg, self.publish = cfg, publish
        self.state, self.since, self.error = "disconnected", now_ms(), None
        self.target = {"host": cfg.hosts[0] if cfg.hosts else "", "ip": "", "port": cfg.port}
        self.core: tc.AppCore | None = None
        self.transport = None
        self.streams: dict[str, StreamState] = {}
        self.messages: collections.deque = collections.deque(maxlen=2000)
        self.events: collections.deque = collections.deque(maxlen=1000)
        self.device: dict = {"raw": {}}
        self._futures: dict[int, asyncio.Future] = {}
        self._rx_bytes = self._tx_bytes = self._media_bytes = 0
        self._media_by_sub: dict[int, int] = {}          # 0 msg, 1 video, 2 audio (re_work/media/NOTES.md)
        from beni.snapshot import FrameStore
        from beni.drive import DriveController
        self.frames = FrameStore()                       # latest GOP of the live HEVC stream
        from beni.livevideo import LiveVideo
        self.live = LiveVideo(self.frames.params)        # MJPEG for browsers (GET /api/video.mjpg)
        self.frames.on_au.append(self.live.feed)
        from beni.livevideo import TsRelay
        self.ts = TsRelay(self.frames)                   # native HEVC as MPEG-TS for go2rtc (GET /api/video.ts)
        self.mp4 = TsRelay(self.frames, "mp4")           # ... and as fragmented MP4 for MSE (GET /api/video.mp4)
        from beni.wifipersist import WifiPersist
        self.wifi = WifiPersist(self, cfg.data_dir)      # keep the home-Wi-Fi passphrase across reboots
        self._wifi_t = 0.0
        self._ack_t = 0.0
        from beni.gallery import MediaServer
        self.media = MediaServer(self, os.environ.get("BENI_SN", "RAARDXXXXXXXXXXX"))   # recordings, :8084
        from beni.brain import Brain
        sfx.configure(cfg.data_dir)                     # the soundboard's render cache (beni/sfx.py)
        self.brain = Brain(self, data_dir=cfg.data_dir)                       # Claude as Beni's brain (beni/brain.py)
        from beni.follow import Follow
        self.follow = Follow(self)                       # follow-me / spotlight (beni/follow.py)
        from beni.eyes import Eyes
        self.eyes = Eyes(self)                           # Beni's eye LEDs (beni/eyes.py)
        self._hello_at = -1e9                            # the last connect hello (_hello)
        from beni.faults import Faults
        self.faults = Faults(self)                       # HMS faults, explained (beni/faults.py)
        from beni.bootlog import BootLog
        self.bootlog = BootLog(self)                     # what the fault monitor did since power-on (black box)
        from beni.robotsettings import RobotSettings
        self.settings = RobotSettings(self, cfg.data_dir)  # volumes, language, name (beni/robotsettings.py)
        from beni.diag import Diag
        self.diag = Diag(self, os.environ.get("BENI_SN", "RAARDXXXXXXXXXXX"))   # diagnostics page (beni/diag.py)
        from beni.camerapath import CameraPath
        self.camera_path = CameraPath(self)              # camera moves round the tracked person (beni/camerapath.py)
        from beni.camera import Camera
        self.camera = Camera(self)                       # camera settings via camera/unified (beni/camera.py)
        from beni.ego import Ego
        self.ego = Ego(self, cfg.data_dir)               # Beni's own personality (beni/ego.py)
        from beni.games import Games
        self.games = Games(self)                         # games, started the app's way (beni/games.py)
        from beni.analytics import AnalyticsLog
        self.analytics = AnalyticsLog(cfg.data_dir)      # what Beni reports for Mondo's cloud (kept local)
        from beni.audio import AudioBridge, TOPIC_PLAYBACK
        self.audio = AudioBridge(lambda plain: self._put_audio(TOPIC_PLAYBACK, plain), self._set_intercom)
        self.drive = DriveController()                   # RC heartbeat source (locked/off by default)
        self.drive.ready = lambda: self.state == "ready"  # never arm (stand up) for a session that isn't there
        from beni.firmware import Firmware
        self.firmware = Firmware(self, cfg.data_dir, os.environ.get("BENI_SN", "RAARDXXXXXXXXXXX"))
        # no driving while a firmware update installs (ours) or while Beni reports an upgrade fault (any source)
        self.drive.blocked = lambda: self.firmware.drive_block() or self.faults.drive_block()
        # driving and following don't mix: the drive stick ends Follow, STOP/Sit end Follow and Watch
        self.drive.on_drive = self.follow.on_person_driving
        self.drive.on_halt = self.follow.on_halt
        from beni.odometry import Odometry
        self.odometry = Odometry(os.path.join(cfg.data_dir, "odometry.json"))   # where Beni is (beni/odometry.py)
        from beni.bbpose import PoseTail
        self.pose = PoseTail(self, os.environ.get("BENI_SN", "RAARDXXXXXXXXXXX"))   # Beni's own pose, :8080 log
        self.odometry.tracker = self.pose
        from beni.senses import Senses
        self.senses = Senses(self, cfg.data_dir)         # gestures + touches, from the same log reads (beni/senses.py)
        self.pose.consumers.append(self.senses.on_tail)
        from beni.nav import NavSense
        self.nav = NavSense(self)                        # distance ahead + obstacle outline (beni/nav.py)
        self.pose.consumers.append(self.nav.on_tail)
        self.pose.extras.append(self.senses.poll_frames)  # and its gesture frame log (every classifier class)
        self.senses.listeners.append(self._on_sense)
        self.drive.status_extra = lambda: {"follow": self.follow.brief(), "odometry": self.odometry.status(trail_points=0),
                                           "lux": self._camera_lux()}
        self._drive_seen = None
        self._rates = {"rx_kbps": 0.0, "tx_kbps": 0.0, "video_kbps": 0.0, "audio_kbps": 0.0, "msg_kbps": 0.0}
        self._rate_t = time.monotonic()
        self._established_at: int | None = None
        self._capture: dict | None = None
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        for s in catalog.streams():
            self.streams[s["key"]] = StreamState(s["key"], s["topic"], s["message"])

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._run(), name="beni-link")
        self.eyes.start()
        if os.environ.get("BENI_POSE_TAIL", "1") != "0":
            self.pose.start()

    async def stop(self):
        self._stop.set()
        self._teardown("stopped")
        if self._task:
            self._task.cancel()

    async def reconnect(self):
        self._event("info", "link", "reconnect requested")
        self._teardown("reconnect requested")

    def _set_state(self, st: str, error: str | None = None):
        if st != self.state or error != self.error:
            self.state, self.since, self.error = st, now_ms(), error
            self._event("info" if not error else "warn", "link", "state -> %s%s" % (st, (": " + error) if error else ""))
            self.publish("link", self.status())

    async def _run(self):
        # Beni locks onto one UDP peer and only lets it go after 3.5 s of silence (re_work/media/fw/
        # CONNECTIVITY.md): a retry sooner than that is ignored, so the first retry waits 4 s.
        backoff = RETRY_FIRST_S
        while not self._stop.is_set():
            try:
                await self._session()
                backoff = RETRY_FIRST_S
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — any failure means: tear down and retry
                if self._established_at is not None:  # a good session ended: retry soon again
                    backoff = RETRY_FIRST_S
                self._teardown(str(e))
                self._set_state("error", str(e))
            if self._stop.is_set():
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 10.0)        # Beni needs ~30 s after a re-provision; retry often

    def _load_identity(self):
        """The pairing from the pair file. Without one, the pairing a phone shared with this gateway during
        onboarding (<data>/onboard.json, same fields), so a gateway set up with only the Android app connects
        as soon as a phone has paired with Beni."""
        try:
            with open(self.cfg.pair_file) as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = None
        if not (isinstance(d, dict) and d.get("identity_priv")) and self.cfg.data_dir:
            try:
                with open(os.path.join(self.cfg.data_dir, "onboard.json")) as f:
                    d = json.load(f).get("identity")
            except (OSError, ValueError, AttributeError):
                d = None
        if not (isinstance(d, dict) and d.get("identity_priv")):
            raise RuntimeError("not paired with Beni yet: no pairing file at %s and no pairing shared by a phone"
                               % self.cfg.pair_file)
        priv = X25519PrivateKey.from_private_bytes(bytes.fromhex(d["identity_priv"]))
        return priv, bytes.fromhex(d["pair_id"]), bytes.fromhex(d["device_pub"])

    async def _resolve(self) -> tuple[str, str]:
        loop = asyncio.get_running_loop()
        last = None
        for h in self.cfg.hosts:
            try:
                infos = await loop.getaddrinfo(h, self.cfg.port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
                return h, infos[0][4][0]
            except OSError as e:
                last = e
        raise OSError("cannot resolve any of %s: %s" % (self.cfg.hosts, last))

    async def _session(self):
        priv, pair_id, dev_pub = self._load_identity()
        host, ip = await self._resolve()
        self.target = {"host": host, "ip": ip, "port": self.cfg.port}
        self._set_state("connecting")
        loop = asyncio.get_running_loop()
        sock = netbind.udp_socket(ip, self.cfg.port)      # bound to Beni's hotspot in the phone's away mode
        if sock is not None:
            self.transport, _ = await loop.create_datagram_endpoint(lambda: _Proto(self), sock=sock)
        else:
            self.transport, _ = await loop.create_datagram_endpoint(lambda: _Proto(self), remote_addr=(ip, self.cfg.port))
        core = tc.AppCore(self._send, priv, pair_id, dev_pub, log=lambda m: self._event("debug", "core", m))
        core.on_plain, core.on_tx = self._on_plain, self._on_tx
        core.ucp.on_media = self._on_media
        core.ucp.hb_payload = self.drive.payload          # RC heartbeat rides in our hb+BAK segments
        self.core = core
        core.start()
        t0 = time.monotonic()
        probed = False
        while not self._stop.is_set():
            if self.core is not core:                   # reconnect() tore this session down: start a new one
                return
            core.ucp.keepalive_s = self.drive.keepalive_s()
            core.tick()
            self._publish_drive()
            self._resolve_futures()
            self._update_rates()
            if core.state in ("init", "open", "hello", "confirm") and self.state == "connecting":
                self._set_state("handshake")
            if core.state == "ready":
                if self.state != "ready":
                    self._established_at = now_ms()
                    self._set_state("ready")
                if not probed:
                    probed = True
                    self.faults.reset()                   # faults belong to one Beni session
                    loop.create_task(self._probe_device())
                    loop.create_task(self._on_ready())
                if time.monotonic() - self._ack_t > 2.0 and self.analytics.to_ack:
                    self._ack_t = time.monotonic()
                    loop.create_task(self._ack_analytics())
                if time.monotonic() - self._wifi_t > 30:      # once per Beni boot (beni/wifipersist.py)
                    self._wifi_t = time.monotonic()
                    loop.create_task(self.wifi.maybe_run())
                    if self.brain.settings.get("listening") and not self.brain.listening:
                        loop.create_task(self.brain.set_listening(True))   # survives gateway restarts
                if time.monotonic() - core.ucp.last_rx > self.cfg.rx_silence_s:
                    raise ConnectionError("no data from Beni for %.0f s" % self.cfg.rx_silence_s)
            elif time.monotonic() - t0 > self.cfg.handshake_timeout_s:
                raise TimeoutError("handshake not complete after %.0f s (state %s)" % (self.cfg.handshake_timeout_s, core.state))
            if core.state == "closed" or (core.state != "sync" and not core.ucp.connected):
                raise ConnectionError("Beni closed the link (ucp:leav / zenoh close)")
            await asyncio.sleep(self.cfg.tick_s)

    def _publish_drive(self):
        key = (self.drive.state, self.drive.reason)
        if key != self._drive_seen:
            self._drive_seen = key
            self._event("warn" if self.drive.state == "armed" else "info", "drive",
                        "drive %s: %s" % (self.drive.state, self.drive.reason))
            self.publish("drive", self.drive.status())

    def _teardown(self, why: str):
        self.drive.stop()                                # never resume driving on a new session
        self._publish_drive()
        for fut, _ in self._futures.values():
            if not fut.done():
                fut.set_exception(ConnectionError(why))
        self._futures.clear()
        if self.core is not None:
            try:
                self.core.close()
            except Exception:
                pass
        if self.transport is not None:
            self.transport.close()
        self.core, self.transport, self._established_at = None, None, None
        self.audio.intercom = False                      # a new session starts with Beni's intercom off
        self._end_capture()
        if self.state != "disconnected":
            self._set_state("disconnected", why)

    # ------------------------------------------------------------------ io
    def _send(self, d: bytes):
        if self.transport is not None:
            self._tx_bytes += len(d)
            self.transport.sendto(d)

    def _on_datagram(self, d: bytes):
        self._rx_bytes += len(d)
        if self.core is not None:
            self.core.on_dgram(d)

    def _on_media(self, sub: int, body: bytes, flags: int | None = None):
        self._media_bytes += len(body)
        self._media_by_sub[sub] = self._media_by_sub.get(sub, 0) + len(body)
        if sub == 2:
            self.audio.on_beni_opus(body)                # Beni's mic (Opus 20 ms) when the intercom is on
        if sub == 1:
            try:
                self.frames.push(body, flags)
            except Exception as e:  # noqa: BLE001 — a bad segment must never break the link
                self._event("debug", "video", "reassembly error: %r" % e)
        cap = self._capture
        if cap:
            if time.monotonic() > cap["until"] or cap["bytes"] > MAX_CAPTURE_BYTES:
                self._end_capture()
            else:
                # extended record keeps the UCP flags (MORE bit) — read by beni.media.iter_records
                try:
                    media.write_record(cap["f"], sub, body, time.time_ns(), flags if flags is not None and flags < 0x20 else None)
                    cap["bytes"] += len(body)
                except OSError as e:                     # disk full etc.: end the capture, never the link
                    self._event("warn", "capture", "media capture stopped: %s" % e)
                    self._end_capture()

    def _end_capture(self):
        cap, self._capture = self._capture, None
        if not cap:
            return
        try:
            cap["f"].close()
        except OSError:
            pass
        self._event("info", "capture", "media capture finished: %s (%d bytes)" % (cap["path"], cap["bytes"]),
                    {"path": cap["path"], "hint": "python -m beni.media %s" % cap["path"]})

    def _put_audio(self, topic: str, plain: bytes):
        if self.core is None or self.core.state != "ready":
            raise ConnectionError("link not ready")
        self.core.put_plain(topic, plain)

    async def _set_intercom(self, on: bool):
        """audio/op 0 = intercom on (Beni streams its mic, accepts playback), 1 = off (live-verified)."""
        from beni import codec
        await self.request("audio/op", codec.encode_request("audio/op", {"operationType": 0 if on else 1}, None))

    def _reply_disconn(self, plain: bytes):
        """device/cmd/vt/disconn_req -> app/cmd/vt/disconn_rsp {retCode 0} (CONNECTIVITY.md): answer so
        the phone gets Beni cleanly; we reconnect when it's free again."""
        try:
            seq, _ = codec.unwrap(plain)
            data = codec.encode_request("vt/disconn_rsp", {"retCode": 0}, None)
            self.core.put_plain("app/cmd/vt/disconn_rsp", tc.wrap_req(seq or 1, data))
            self._event("info", "link", "a phone asked for Beni: handing over")
        except Exception:  # noqa: BLE001
            pass

    async def _ack_analytics(self):
        """Acknowledge analytics events (gateway/analytics_event_receipt) so Beni stops re-offering them."""
        for _ in range(8):                            # up to 40 ids per tick: a receipt holds only 5
            r = self.analytics.take_receipt()
            if not r:
                return
            try:
                await self.request("gateway/analytics_event_receipt",
                                   codec.encode_request("gateway/analytics_event_receipt", r, None))
            except Exception:  # noqa: BLE001 - Beni re-offers anything not acknowledged
                return

    def _on_hms_action(self, plain: bytes):
        """device/cmd/hms/action_request -> remember it (faults.on_action_request) and answer with
        app/cmd/hms/action_response {commandId, actionId, resultCode 0, dispatcherInstanceId, deliveryStoreId},
        echoing the request, as the app does (ROUTES_GAP.md §3 #3)."""
        try:
            from beni import proto
            seq, data = codec.unwrap(plain)
            d = proto.decode("HmsActionRequestData", data)
            p = self.faults.on_action_request(d)
            self._event("warn", "hms", "Beni: %s (%s)" % (p["title"], p["detail"]))
            self.publish("hms_prompt", p)
            rsp = codec.encode_request("hms/action_response", {
                "commandId": d.get("commandId", 0), "actionId": d.get("actionId", 0), "resultCode": 0,
                "dispatcherInstanceId": d.get("dispatcherInstanceId", 0),
                "deliveryStoreId": d.get("deliveryStoreId") or ""}, None)
            # header-less, with a 16-byte delivery store id (the codec pads it): the only form Beni's converter takes
            self.core.put_plain("app/cmd/hms/action_response", tc.pb_bytes(2, rsp))
        except Exception as e:  # noqa: BLE001
            self._event("warn", "hms", "action_request not handled: %s" % e)

    def _camera_lux(self):
        """The camera's light level (status/camera/status.curLux): obstacle avoidance turns off below 10 lux
        and comes back at 15 (re_work/media/fw/OBSTACLE.md)."""
        st = self.streams.get("status/camera/status")
        v = (st.value if st else None) or {}
        return v.get("curLux")

    async def _on_ready(self):
        """Once per session: set Beni's clock (it has no NTP; its cloud TLS needs it), make sure automatic
        event clips (snapback) are off, and fetch the active faults."""
        await asyncio.sleep(1.0)
        rtt = 0.0
        try:
            t0 = time.monotonic()
            await self.request("common/ping", codec.encode_request("common/ping", {"pingData": b"beni-local".hex()}, None), 3000)   # padded to 16 B
            rtt = (time.monotonic() - t0) * 1000
        except Exception:  # noqa: BLE001
            pass
        self._spawn_bg(self._fix_clock(rtt))            # reads the black box first: never holds up the rest
        path = "snapback/capture_control"
        try:
            await self.request(path, codec.encode_request(path, {"enabled": 0, "manualCaptureEnabled": 0,
                                                                 "captureVersion": 1}, None), 3000)
        except Exception as e:  # noqa: BLE001
            self._event("warn", "link", "%s on connect: %s" % (path, e))
        await self.faults.query()
        await self.ego.on_connect()
        try:
            done = await self.settings.keep_language()   # Beni's spoken clips in the chosen language (English)
            if done:
                self._event("info", "settings", done)
            await self.settings.keep_volume()            # restore the volume if a past session left Beni muted
        except Exception as e:  # noqa: BLE001
            self._event("warn", "settings", "checking Beni's voice language: %s" % e)
        async def boot_log():                            # the start-up beeps, explained for the app and the brain
            try:
                await self.bootlog.status(refresh=True)
            except Exception as e:  # noqa: BLE001
                self._event("warn", "faults", "reading the boot log: %s" % e)
        self._spawn_bg(boot_log())                       # on its own: never holds up the firmware resume
        try:
            await self.firmware.on_ready()               # an update a gateway restart left behind
        except Exception as e:  # noqa: BLE001
            self._event("warn", "firmware", "resuming the update: %s" % e)
        await self._hello()
        if self.audio.listeners or self.audio.talkers:   # the brain's ear (or a talker) outlived the old session
            try:
                await self.audio._ensure_intercom()
            except Exception as e:  # noqa: BLE001
                self._event("warn", "audio", "intercom on reconnect: %s" % e)

    def _spawn_bg(self, coro) -> asyncio.Task:
        """A background task the loop keeps a reference to until it ends (unreferenced tasks can be dropped)."""
        task = asyncio.get_running_loop().create_task(coro)
        self._bg = getattr(self, "_bg", set())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return task

    async def _fix_clock(self, rtt_ms: float):
        """Beni's clock: only corrected when it is really off. A correction jumps it, and its obstacle avoidance
        loses its sensor timing for a moment (0xF0080003 and the error beep, live 2026-11-20: a -1.2 s correction
        at connect). The gateway times everything with its own clock, so a second or two is fine."""
        try:
            skew = await asyncio.wait_for(self._clock_skew(), CLOCK_READ_S)
        except asyncio.TimeoutError:
            skew = None
        if skew is not None and abs(skew) <= CLOCK_FIX_S:
            return
        path = "time/correction"
        try:
            await self.request(path, codec.encode_request(path, {"timestamp": int(time.time() * 1000),
                                                                 "offset": int(rtt_ms / 2)}, None), 3000)
            if skew is not None:
                self._event("info", "link", "Beni's clock was %+.0f s off: corrected" % skew)
        except Exception as e:  # noqa: BLE001
            self._event("warn", "link", "%s on connect: %s" % (path, e))

    async def _clock_skew(self) -> float | None:
        """Seconds Beni's clock is ahead of ours, from its black box's HTTP Date (whole seconds; +0.5 for the
        truncation), or None if that can't be read."""
        import email.utils
        pose = getattr(self, "pose", None)
        if pose is None:
            return None
        try:
            t0 = time.time()
            r = await pose._get("/sorties")
            t1 = time.time()
            d = r.headers.get("date")
            return email.utils.parsedate_to_datetime(d).timestamp() + 0.5 - (t0 + t1) / 2 if d else None
        except Exception:  # noqa: BLE001
            return None

    async def _hello(self):
        """Connected: a short chime from Beni's own sounds and a flash of its eyes (brain setting connect_hello;
        at most once every HELLO_EVERY_S, so a flapping link doesn't chirp all day)."""
        b = getattr(self, "brain", None)
        if b is not None and not b.settings.get("connect_hello", True):
            return
        now = time.monotonic()
        if now - self._hello_at < HELLO_EVERY_S:
            return
        self._hello_at = now
        try:
            self.eyes.flash()
            from beni import sfx
            for i, path in enumerate(HELLO_SOUNDS):
                if i:
                    await asyncio.sleep(0.35)
                await sfx.play_device(self, path, 0.5)
            self._event("info", "link", "said hello (chime and eyes)")
        except Exception as e:  # noqa: BLE001 - a missed hello is harmless
            self._event("warn", "link", "hello on connect: %s" % e)

    def _on_tx(self, topic: str, plain: bytes):
        self._log_msg("tx", topic, plain, None)

    def _on_plain(self, topic: str, plain: bytes):
        decoded = None
        if topic.endswith("/vt/disconn_req"):              # a phone logged in over BLE wants Beni: hand over
            self._reply_disconn(plain)
        elif topic.endswith("/hms/action_request"):        # Beni explains a refusal: show it, and answer
            self._on_hms_action(plain)
        key = catalog.stream_key(topic)
        if key is not None:
            decoded = codec.decode_stream(topic, plain)
            st = self.streams.get(key) or self.streams.setdefault(key, StreamState(key, topic))
            st.value, st.ts, st.count = decoded, now_ms(), st.count + 1
            if key == "status/scheduler/status":         # Beni is the authority for lock/pause
                self.drive.observe_robot(decoded.get("isLocked"), decoded.get("isPaused"))
            elif key == "status/gateway/analytics_event_transfer":
                self.analytics.record(decoded)
            elif key == "status/robot/status":
                sch = self.streams.get("status/scheduler/status")
                self.drive.record(decoded, sch.value if sch else None)
                self.odometry.update(decoded.get("velocity"), self.drive.heading, decoded.get("robotState") == 3)
            elif key == "status/hms/active_snapshot":
                self.faults.on_snapshot(decoded or {})
            elif key == "status/hms/event_broadcast":
                self.faults.on_event(decoded or {})
            st._times.append(st.ts)
            self.publish("state", {"key": key, "data": st.as_dict()})
        self._log_msg("rx", topic, plain, decoded)

    def _log_msg(self, d: str, topic: str, plain: bytes, decoded):
        seq, _ = codec.unwrap(plain)
        secret = codec.is_secret_topic(topic)       # Wi-Fi passphrases: never keep the bytes
        m = {"ts": now_ms(), "dir": d, "topic": topic, "kind": "sealed", "seq": seq,
             "decoded": codec.REDACTED if secret and decoded is None else codec.redact(decoded),
             "raw_hex": codec.REDACTED if secret else plain.hex(), "size": len(plain)}
        self.messages.append(m)
        self.publish("messages", m)

    def _event(self, level: str, source: str, message: str, data=None):
        e = {"ts": now_ms(), "level": level, "source": source, "message": message, "data": data}
        self.events.append(e)
        if level != "debug":
            self.publish("events", e)

    def _update_rates(self):
        t = time.monotonic()
        dt = t - self._rate_t
        if dt >= 1.0:
            k = lambda n: round(n * 8 / 1000 / dt, 1)
            subs = self._media_by_sub
            self._rates = {"rx_kbps": k(self._rx_bytes), "tx_kbps": k(self._tx_bytes),
                           "video_kbps": k(subs.get(1, 0)), "audio_kbps": k(subs.get(2, 0)), "msg_kbps": k(subs.get(0, 0))}
            self._rx_bytes = self._tx_bytes = self._media_bytes = 0
            self._media_by_sub = {}
            self._rate_t = t
            if self.state == "ready":
                self.publish("link", self.status())

    # ------------------------------------------------------------------ rpc
    def _resolve_futures(self):
        if self.core is None:
            return
        for seq in [s for s in self._futures if s in self.core.responses_raw]:
            fut, want = self._futures[seq]
            topic, plain = self.core.responses_raw.pop(seq)
            self.core.responses.pop(seq, None)
            if want and not (topic.endswith(want) or want.endswith(topic)):   # same seqNum, another topic
                continue                               # (one of Beni's own requests): not our reply
            del self._futures[seq]
            if not fut.done():
                fut.set_result((topic, plain))
        if len(self.core.responses_raw) > 256:         # replies nobody waits for any more
            for seq in list(self.core.responses_raw)[:-64]:
                self.core.responses_raw.pop(seq, None)
                self.core.responses.pop(seq, None)

    async def request(self, path: str, data: bytes, timeout_ms: int | None = None,
                      envelope: str | None = None) -> tuple[str, bytes, float]:
        if self.state != "ready" or self.core is None:
            raise ConnectionError("link not ready (%s)" % self.state)
        cmd = catalog.command(path) or {}
        timeout = (timeout_ms or cmd.get("timeout_ms") or 5000) / 1000
        t0 = time.monotonic()
        envelope = envelope or ONEWAY_ENVELOPE.get(path)
        if envelope in ("none", "empty", "both") and cmd and not cmd.get("rsp_topic"):
            # one-way without the seqNum header: Beni's bridge drops some one-ways that carry one (eyes.py),
            # and others that don't; it checks per topic and drops the wrong form silently, so "both" sends
            # each form once and the right one gets through (re_work/media/fw/MOTION.md §4.4)
            hdr = tc.pb_bytes(1, b"") if envelope == "empty" else b""
            self.core.put_plain(cmd.get("req_topic") or ("app/cmd/" + path), hdr + tc.pb_bytes(2, data))
            if envelope != "both":
                return "", b"", (time.monotonic() - t0) * 1000
        seq = self.core.request("/cmd/" + path, data, topic=cmd.get("req_topic"))
        if (cmd and not cmd.get("rsp_topic")) or path in NO_ACK:   # one-way, or Beni never acks it
            self.core.pending.pop(seq, None)
            return "", b"", (time.monotonic() - t0) * 1000
        fut = asyncio.get_running_loop().create_future()
        self._futures[seq] = (fut, cmd.get("rsp_topic"))
        try:
            topic, plain = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise TimeoutError("no reply to %s in %.1f s (Beni drops requests it cannot parse)" % (path, timeout))
        finally:                                       # answered, timed out or cancelled: forget it
            self._futures.pop(seq, None)
            if self.core is not None:
                self.core.pending.pop(seq, None)
        return topic, plain, (time.monotonic() - t0) * 1000

    # ------------------------------------------------------------------ device info
    async def _probe_device(self):
        from beni import device as dev
        raw = {}
        for path in dev.PROBES:
            try:
                _, plain, _ = await self.request(path, b"", 6000)
                raw[path] = codec.decode_reply(path, plain)
            except Exception as e:  # noqa: BLE001
                raw[path] = {"_error": str(e)}
        self.device = dev.build(raw, self.target, os.environ.get("BENI_SN") or None)
        self._event("info", "device", "device info refreshed")
        self.publish("device", self.device)

    # ------------------------------------------------------------------ status
    def _on_sense(self, ev: dict):
        """A gesture or touch: to the app (WebSocket "senses"), the brain (chat note, Claude's reaction) and the
        event's binding (a sound, the eyes, stop, follow, dance)."""
        from beni.senses import Senses, run_action
        pub = Senses.public(ev)
        self.publish("senses", pub)
        if ev["kind"] == "motion":
            return
        done = None
        if ev.get("action") not in (None, "none", "brain") and not ev.get("claimed"):
            loop = asyncio.get_running_loop()

            async def act():
                try:
                    did = await run_action(self, ev)
                except Exception as e:  # noqa: BLE001 - any failure is shown in the chat, not lost in a task
                    did = "failed: %s" % (str(e)[:120] or type(e).__name__)
                ev["did"] = did
                self.brain.note_sense(ev, did)
            done = loop.create_task(act(), name="sense-action")
            self._sense_tasks = getattr(self, "_sense_tasks", set())
            self._sense_tasks.add(done)
            done.add_done_callback(self._sense_tasks.discard)
        self.brain.on_sense(ev, acting=done is not None)

    def status(self) -> dict:
        c = self.core
        u = c.ucp.st if c else {}
        return {
            "state": self.state, "since": self.since, "target": self.target, "error": self.error,
            "ucp": {"rx_dgrams": u.get("dgrams", 0), "rx_segs": u.get("segs", 0), "in_order": u.get("in_order", 0),
                    "held": u.get("held", 0), "dup": u.get("dup", 0), "tx_acks": u.get("acks_tx", 0),
                    "rc_hb_tx": u.get("rc_hb_tx", 0), "rexmit": u.get("rexmit_tx", 0), "rcv_nxt": c.ucp.rcv_nxt if c else 0,
                    "peer_una": c.ucp.peer_una if c else None, **self._rates},
            "zenoh": {"keyexprs": len(c.keymap) if c else 0, "lease_ms": c.lease_ms if c else None,
                      "zid": c.zid.hex() if c else None},
            "secure": {"sid": c.chan.session_id.hex() if c and c.chan else None,
                       "seq_tx": c.chan.tx_seq if c and c.chan else 0,
                       "seq_rx": c.chan.rx_count if c and c.chan else 0,
                       "established_at": self._established_at, "rekeys": 0},
        }

    def state_snapshot(self) -> dict:
        return {k: s.as_dict() for k, s in self.streams.items()}

    # ------------------------------------------------------------------ video
    async def snapshot(self, width: int | None = 1280, mode: str = "latest") -> tuple[bytes, dict]:
        return await self.frames.snapshot(width, mode)

    def video_status(self) -> dict:
        return {"live": True, **self.frames.status(), "video_kbps": self._rates.get("video_kbps", 0.0),
                "mjpeg": self.live.status()}

    # ------------------------------------------------------------------ debug
    def start_media_capture(self, seconds: float) -> str:
        seconds = float(seconds)
        if not math.isfinite(seconds) or not 0 < seconds <= MAX_CAPTURE_S:
            raise ValueError("seconds must be 0..%d" % MAX_CAPTURE_S)
        os.makedirs(os.path.join(self.cfg.data_dir, "captures"), exist_ok=True)
        path = os.path.join(self.cfg.data_dir, "captures", "media-%d.bin" % int(time.time()))
        if self._capture:
            self._capture["f"].close()
        self._capture = {"f": open(path, "wb"), "path": path, "until": time.monotonic() + seconds, "bytes": 0}
        self._event("info", "capture", "media capture started for %.0f s -> %s" % (seconds, path))
        return path
