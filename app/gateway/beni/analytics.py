"""Local log of the analytics/telemetry events Beni hands to the app for upload to Mondo's cloud.

Beni publishes them on status/gateway/analytics_event_transfer (GatewayAnalyticsEventTransferData:
deliveryId, occurredAtMs, eventId, producer, count, attributesJson). The official app acts as the
"gateway" that uploads them; we only keep them here, so the user can see what Beni reports. Seen live
2026-11-17: MD_Sampling (speeds, avoidance state, room illuminance, joystick activity...),
hms_device_observation / hms_fault_assert / hms_fault_clear, MD_Device_Boot, MD_Stand_Up,
MD_Behavior_Play (behaviour animation files, e.g. "111/X00001085.mba").

Every event is acknowledged with gateway/analytics_event_receipt {acceptedCount, acceptedDeliveryIds[{deliveryId}]}
(re_work/media/fw/ROUTES_GAP.md §3 #8), batched every ACK_EVERY_S, so Beni stops re-offering them and its queue
empties (they never reach the cloud from here anyway). Entries are also de-duplicated by deliveryId.
"""
from __future__ import annotations

import collections
import json
import os
import time


def _text(hexstr: str | None, n: int | None = None) -> str:
    try:
        b = bytes.fromhex(hexstr or "")
    except ValueError:
        return ""
    if n is not None:
        b = b[:n]
    return b.rstrip(b"\x00").decode("utf-8", errors="replace")


ACK_EVERY_S = 2.0
ACK_MAX = 5           # Beni's receipt struct holds at most 5 ids: more and md_videotrans drops it (emulated 2026-11-20)


class AnalyticsLog:
    MAX_FILE = 20 * 1024 * 1024

    def __init__(self, data_dir: str | None):
        self.path = os.path.join(data_dir, "analytics.jsonl") if data_dir else None
        self.recent: collections.deque = collections.deque(maxlen=1000)
        self.seen: collections.OrderedDict = collections.OrderedDict()
        self.counts: collections.Counter = collections.Counter()
        self.offers = 0
        self.to_ack: list[str] = []
        self.acked = 0
        self._load()

    def _load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    self._index(e)
        except OSError:
            pass

    def _index(self, e: dict):
        self.seen[e["delivery_id"]] = True
        while len(self.seen) > 50000:
            self.seen.popitem(last=False)
        self.counts[e["event"]] += 1
        self.recent.append(e)

    def record(self, decoded: dict) -> dict | None:
        """Called with each decoded analytics_event_transfer. Returns the new entry, or None if seen."""
        self.offers += 1
        did = (decoded.get("deliveryId") or "").lower()
        if did and did not in self.to_ack:
            self.to_ack.append(did)                    # re-offers are acknowledged again: Beni wants a receipt
        if not did or did in self.seen:
            return None
        attrs_raw = _text(decoded.get("attributesJson"), decoded.get("attributesJsonLen"))
        try:
            attrs = json.loads(attrs_raw)
        except ValueError:
            attrs = {"_raw": attrs_raw}
        e = {"delivery_id": did, "event": _text(decoded.get("eventId")), "producer": _text(decoded.get("producer")),
             "occurred_ms": decoded.get("occurredAtMs"), "count": decoded.get("count"),
             "received_ms": int(time.time() * 1000), "attributes": attrs}
        self._index(e)
        if self.path:
            try:
                if os.path.exists(self.path) and os.path.getsize(self.path) > self.MAX_FILE:
                    os.replace(self.path, self.path + ".1")
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
            except OSError:
                pass
        return e

    def query(self, limit: int = 200, event: str = "") -> dict:
        rows = [e for e in reversed(self.recent) if not event or e["event"] == event][:max(1, min(limit, 1000))]
        return {"total_unique": sum(self.counts.values()), "offers_seen": self.offers,
                "by_event": dict(self.counts.most_common()), "events": rows}

    def take_receipt(self) -> dict | None:
        """The next receipt to send (up to ACK_MAX ids), or None."""
        if not self.to_ack:
            return None
        ids, self.to_ack = self.to_ack[:ACK_MAX], self.to_ack[ACK_MAX:]
        self.acked += len(ids)
        return {"acceptedCount": len(ids), "acceptedDeliveryIds": [{"deliveryId": i} for i in ids]}
