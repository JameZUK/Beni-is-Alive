"""Scan the room into the map: Beni turns its head round (body still), Claude's vision names the notable things in
each picture with where they are across the frame and roughly how far, and each one is placed on the map
(beni/odometry.py, kind "seen") from Beni's heading, the head angle and the camera's field of view. Seen things can
then be tapped on the map or named to the brain ("go to the sofa"); Beni stops short of them and faces them.

Distances are monocular estimates from a camera ~10 cm off the floor, so positions are rough (tens of cm at 2 m);
scanning again from somewhere else refines a thing seen before (positions are averaged when the name matches and
it is within MERGE_M).
"""
from __future__ import annotations

import base64
import math

HFOV_DEG = 100.0           # the head camera's horizontal field of view (live view 960x720), approx.
STOPS = (-100, -50, 0, 50, 100)
MAX_THINGS = 12
MIN_CONF = 0.35
DIST_RANGE = (0.3, 8.0)

REPORT_TOOL = {
    "name": "report_things",
    "description": "Report the notable things visible in the pictures, for placing them on the robot's map.",
    "input_schema": {
        "type": "object",
        "properties": {"things": {"type": "array", "maxItems": MAX_THINGS, "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "short, lowercase, how a person would call it: 'sofa', "
                                                          "'tv', 'kitchen door', 'red ball'"},
                "picture": {"type": "integer", "minimum": 1, "description": "the picture it is best seen in"},
                "x": {"type": "number", "minimum": 0, "maximum": 1,
                      "description": "horizontal centre of it in that picture: 0 = left edge, 1 = right edge"},
                "distance_m": {"type": "number", "minimum": 0.2, "maximum": 10,
                               "description": "rough distance from the camera to its nearest part, metres"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
            "required": ["name", "picture", "x", "distance_m"], "additionalProperties": False}}},
        "required": ["things"], "additionalProperties": False}}

PROMPT = ("These pictures are from a small floor robot's camera (about 10 cm above the floor, a wide lens of about "
          "%d degrees across), taken by turning its head on the spot. Picture headings: %s. List the notable things a "
          "person might ask the robot to go to: furniture, doors, appliances, plants, toys or objects on the floor, "
          "people or pets. One entry per real thing: if it appears in two pictures, report it once from the picture "
          "where it is most central. Skip walls, ceiling, floor and anything you can't name. Estimate distances "
          "from the robot's low viewpoint. At most %d things.")


def place_of(x0: float, y0: float, heading: float, head_deg: float, frac_x: float, dist: float) -> tuple[float, float, float]:
    """Map position of something seen at `frac_x` across a picture taken with the head at `head_deg` (+ right) while
    the body faced `heading` (deg, + = clockwise; map: x right, y ahead at heading 0). Returns (x, y, bearing)."""
    b = heading + head_deg + (frac_x - 0.5) * HFOV_DEG
    r = math.radians(b)
    return x0 + dist * math.sin(r), y0 + dist * math.cos(r), b


def _things_from_text(text: str) -> list:
    """A JSON list (or {"things": [...]}) somewhere in a text reply."""
    import json
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = text.find(opener), text.rfind(closer)
        if 0 <= i < j:
            try:
                v = json.loads(text[i:j + 1])
            except ValueError:
                continue
            v = v.get("things") if isinstance(v, dict) else v
            if isinstance(v, list):
                return v
    return []


class Scanner:
    def __init__(self, brain):
        self.brain = brain
        self.last: dict | None = None

    async def scan(self, wide: bool = True) -> dict:
        b = self.brain
        link = b.link
        odo = getattr(link, "odometry", None)
        if odo is None or odo.heading is None:
            raise RuntimeError("Beni isn't reporting its heading yet, so things can't be placed on the map")
        if b.client is None:
            raise RuntimeError("no Anthropic API key, so I can't recognise things")
        x0, y0, heading = odo.x, odo.y, float(link.drive.heading if link.drive.heading is not None else odo.heading)
        stops = STOPS if wide else (-50, 0, 50)
        shots = await b._sweep(stops, width=800)
        if not shots:
            raise RuntimeError("no pictures (stopped?)")
        labels = ", ".join("%d = %s" % (i + 1, "straight ahead" if a == 0 else "%d deg %s" % (abs(a), "left" if a < 0 else "right"))
                           for i, (a, _) in enumerate(shots))
        content: list = []
        for i, (a, jpg) in enumerate(shots):
            content += [{"type": "text", "text": "Picture %d:" % (i + 1)},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                     "data": base64.standard_b64encode(jpg).decode()}}]
        content.append({"type": "text", "text": PROMPT % (HFOV_DEG, labels, MAX_THINGS)})
        from beni.brain import MODEL
        # Opus 5.5 doesn't take a forced tool_choice: ask for the tool and read JSON text as a fallback
        try:
            resp = await b.client.messages.create(
                model=MODEL, max_tokens=2000, tools=[REPORT_TOOL],
                system="You map rooms for a small robot. Always answer by calling report_things, once.",
                messages=[{"role": "user", "content": content}], output_config={"effort": "low"})
        except Exception as e:  # noqa: BLE001 - API / network
            raise RuntimeError("couldn't recognise things right now (%s)" % type(e).__name__) from e
        use = next((c for c in resp.content if getattr(c, "type", "") == "tool_use"), None)
        things = (getattr(use, "input", None) or {}).get("things") if use is not None else None
        if things is None:
            text = " ".join(getattr(c, "text", "") for c in resp.content if getattr(c, "type", "") == "text")
            things = _things_from_text(text)
        things = things or []
        placed = []
        for t in things[:MAX_THINGS]:
            try:
                k = int(t["picture"]) - 1
                if not 0 <= k < len(shots) or float(t.get("confidence", 1.0)) < MIN_CONF:
                    continue
                dist = max(DIST_RANGE[0], min(DIST_RANGE[1], float(t["distance_m"])))
                x, y, bearing = place_of(x0, y0, heading, shots[k][0], float(t["x"]), dist)
                name = odo.add_seen(str(t["name"]), x, y, {"distance_m": round(dist, 2), "confidence": t.get("confidence")})
                placed.append({"name": name, "x": round(x, 2), "y": round(y, 2), "distance_m": round(dist, 1),
                               "bearing": round(((bearing - heading + 180) % 360) - 180)})
            except (KeyError, TypeError, ValueError):
                continue
        self.last = {"things": placed, "pictures": len(shots)}
        return self.last

    @staticmethod
    def describe(r: dict) -> str:
        if not r["things"]:
            return "I looked all round but couldn't pick out anything to put on the map."
        parts = []
        for t in r["things"]:
            b = t["bearing"]
            way = "ahead" if abs(b) < 15 else "behind" if abs(b) > 165 else "%d deg %s" % (abs(b), "right" if b > 0 else "left")
            parts.append("%s (%.1f m, %s)" % (t["name"], t["distance_m"], way))
        return "Put %d things on the map: %s. You can go to any of them with places go." % (len(parts), "; ".join(parts))
