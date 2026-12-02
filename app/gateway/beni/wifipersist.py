"""Keep Beni's home-Wi-Fi passphrase across reboots.

Live findings (2026-11-17, re_work/secure5/WIFI_PERSIST.md and docs/command_semantics.md):
  - Beni boots into its own hotspot every time and does not rejoin the home Wi-Fi by itself (5-minute
    no-intervention test). The official app moves it back with the passphrase Beni reports (wifi_scan
    recentSsid/recentPsk, "recent Wi-Fi" flow); our helper host keeper does the same (beni_ap_session --recent).
  - The passphrase survives a reboot only if the LAST provisioning (with a bare broker hostname as
    mqttEndpoint, like the app) happened over the LAN, i.e. while Beni was already on the home Wi-Fi
    (kept 2/2); provisioning over the hotspot is not persisted (lost 1/1). A malformed endpoint
    ("mqtt://host:port") never persisted.
So: after each Beni boot, once it is on the LAN, re-provision the SAME network over the LAN. The
passphrase is read from Beni and sent straight back; it never leaves this process (the topics are
redacted in logs, see codec.SECRET_TOPICS). Runs once per Beni boot, never while Beni is being driven.
"""
from __future__ import annotations

import json
import os
import time

from beni import codec

BROKER = os.environ.get("BENI_MQTT_HOST", "cn-mqtttest.mondorobotics.com")   # bare host, as the app sends it
SECURITY_WPA2 = 3
MIN_UPTIME_S = 20.0
# Off in the phone's away mode: there Beni is on its own hotspot on purpose, and re-provisioning the home
# Wi-Fi would pull it off the hotspot the phone drives it over.
ENABLED = os.environ.get("BENI_WIFI_PERSIST", "1").lower() not in ("0", "false", "no", "")
MAX_TRIES = 3            # failed re-provisions per Beni boot before waiting for the next boot


class WifiPersist:
    def __init__(self, link, data_dir: str | None):
        self.link = link
        self.path = os.path.join(data_dir, "wifi_persist.json") if data_dir else None
        self.done_boot: float | None = None
        self.last: dict = {}
        self.running = False
        self._tries, self._tries_boot = 0, None
        try:
            with open(self.path) as f:
                d = json.load(f)
            self.done_boot, self.last = d.get("done_boot"), d.get("last", {})
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        if not self.path:
            return
        try:
            with open(self.path + ".tmp", "w") as f:
                json.dump({"done_boot": self.done_boot, "last": self.last}, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass

    def _stream(self, key: str) -> dict:
        """A status value from THIS session only: the streams keep the last session's values, and the old
        scheduler timestamp after an outage made the boot time look new (two needless re-provisions)."""
        st = self.link.streams.get(key)
        if st is None:
            return {}
        if hasattr(self.link, "_established_at"):         # (test links have no sessions)
            est, ts = self.link._established_at, getattr(st, "ts", 0)
            if est is None or not ts or ts < est:
                return {}
        return st.value or {}

    def boot_epoch(self) -> float | None:
        """Wall-clock time Beni booted, from its monotonic scheduler timestamp."""
        ns = self._stream("status/scheduler/status").get("timestampNs")
        return time.time() - ns / 1e9 if ns else None

    def uptime(self) -> float | None:
        ns = self._stream("status/scheduler/status").get("timestampNs")
        return ns / 1e9 if ns else None

    async def maybe_run(self) -> dict | None:
        """Call periodically while the link is up: runs once per Beni boot."""
        if not ENABLED or self.running or self.link.state != "ready":
            return None
        be, up = self.boot_epoch(), self.uptime()
        if be is None or up is None or up < MIN_UPTIME_S:
            return None
        if self.done_boot is not None and abs(be - self.done_boot) < 120:
            return None                                   # already done for this boot
        tries = self._tries if self._tries_boot is not None and abs(be - self._tries_boot) < 120 else 0
        if tries >= MAX_TRIES:
            return None                                   # keeps failing on this boot: wait for the next one
        self._tries_boot, self._tries = be, tries + 1
        if self.link.drive.state in ("armed", "paused"):
            return None                                   # never blip Wi-Fi under a drive
        return await self.run(be)

    async def _cmd(self, path: str, data: dict, timeout_ms: int = 6000) -> dict:
        _, plain, _ = await self.link.request(path, codec.encode_request(path, data, None), timeout_ms)
        return {k: v for k, v in codec.decode_reply(path, plain).items() if not k.startswith("_")} if plain else {}

    async def run(self, boot_epoch: float | None = None) -> dict:
        self.running = True
        res: dict = {"at": int(time.time() * 1000), "broker": BROKER}
        try:
            # Read the saved network straight from Beni's reply (raw, before redaction).
            _, plain, _ = await self.link.request("nm/wifi_scan", codec.encode_request(
                "nm/wifi_scan", {"forceScan": 0, "maxCount": 4}, None), 8000)
            from beni import proto
            _, d = proto.unwrap_rsp("nm/wifi_scan", plain)
            ssid = bytes.fromhex(d.get("recentSsid") or "")[:d.get("recentSsidLen", 0)]
            psk = bytes.fromhex(d.get("recentPsk") or "")[:d.get("recentPskLen", 0)]
            del d
            if not ssid or len(psk) < 8:
                res.update(ok=False, reason="Beni has no saved passphrase (keeper fallback needed)")
                return res
            uuid = os.urandom(16).hex()
            c = await self._cmd("nm/wifi_connect", {"ssidLen": len(ssid), "ssid": ssid.hex(), "pskLen": len(psk),
                                                    "psk": psk.hex(), "security": SECURITY_WPA2, "timeoutSec": 0,
                                                    "uuid": uuid})
            psk = b""
            res["connect"] = c.get("result")
            s = await self._cmd("nm/wifi_provision_start", {"triggerSource": 2, "uuid": uuid,
                                                            "mqttEndpointLen": len(BROKER),
                                                            "mqttEndpoint": BROKER.encode().hex()})
            res["start"] = s.get("result")
            m = await self._cmd("nm/wifi_provision_commit", {"triggerSource": 2, "uuid": uuid})
            res["commit"] = m.get("result")
            res.update(ok=res["connect"] == 0 and res["start"] == 0 and res["commit"] == 0,
                       ssid=ssid.decode("utf-8", "replace"), uuid=uuid)
            if res["ok"]:
                self.done_boot = boot_epoch if boot_epoch is not None else self.boot_epoch()
            return res
        except Exception as e:  # noqa: BLE001
            res.update(ok=False, reason="%s: %s" % (type(e).__name__, e))
            return res
        finally:
            self.running = False
            self.last = res
            self._save()
            try:
                self.link._event("info" if res.get("ok") else "warn", "wifi",
                                 "Wi-Fi persist: %s" % ("re-provisioned %s over the LAN" % res.get("ssid") if res.get("ok")
                                                        else res.get("reason", "failed")), {k: v for k, v in res.items()})
            except Exception:  # noqa: BLE001
                pass

    def status(self) -> dict:
        be = self.boot_epoch()
        return {"broker": BROKER, "beni_uptime_s": round(self.uptime() or 0), "done_for_this_boot":
                bool(be and self.done_boot and abs(be - self.done_boot) < 120), "running": self.running, "last": self.last}
