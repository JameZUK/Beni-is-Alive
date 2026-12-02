"""Scanning the room into the map (beni/scan.py) and going to seen things / points (beni/odometry.py)."""
import asyncio
import math
from types import SimpleNamespace as NS

import pytest

from beni import scan as S
from beni.odometry import Odometry


def test_place_of_combines_heading_head_angle_and_frame_position():
    x, y, b = S.place_of(0, 0, heading=0, head_deg=0, frac_x=0.5, dist=2)
    assert (round(x, 6), round(y, 6), b) == (0, 2, 0)                      # dead ahead
    x, y, b = S.place_of(1, 1, heading=90, head_deg=-50, frac_x=1.0, dist=1)   # right edge of a picture 50 deg left
    assert b == pytest.approx(90 - 50 + S.HFOV_DEG / 2)
    assert (x, y) == pytest.approx((1 + math.sin(math.radians(b)), 1 + math.cos(math.radians(b))))


def test_seen_things_merge_and_never_overwrite_named_places():
    odo = Odometry(None)
    odo.update(0, 0.0, True)
    odo.remember("sofa")
    assert odo.add_seen("sofa", 2.0, 0.0) == "sofa 2"                   # the person's 'sofa' is kept
    assert odo.add_seen("sofa", 2.4, 0.2) == "sofa 2"                   # seen again nearby: refined
    assert odo.places["sofa 2"]["x"] == pytest.approx(2.2) and odo.places["sofa 2"]["sightings"] == 2
    assert odo.add_seen("sofa", 6.0, 6.0) == "sofa 3"                   # far away: another one
    kinds = {p["name"]: p["kind"] for p in odo.status()["places"]}
    assert kinds["sofa"] == "place" and kinds["sofa 2"] == kinds["sofa 3"] == "seen"
    assert odo.clear_seen() == 2 and set(odo.places) == {"start", "sofa"}
    t = odo.point_target(0.0, -2.0)
    assert t["distance"] == pytest.approx(2.0) and abs(t["bearing"]) == pytest.approx(180.0)


def test_scan_places_what_claude_reports(tmp_path):
    odo = Odometry(None)
    odo.update(0, 90.0, True)                                           # facing right on the map
    shots = [(-50.0, b"\xff\xd8a"), (0.0, b"\xff\xd8b"), (50.0, b"\xff\xd8c")]

    class Brain:
        link = NS(odometry=odo, drive=NS(heading=90.0))

        async def _sweep(self, stops, width=640):
            return shots

        class client:
            class messages:
                @staticmethod
                async def create(**kw):
                    assert kw["tools"][0]["name"] == "report_things" and len(kw["messages"][0]["content"]) == 7
                    return NS(content=[NS(type="tool_use", input={"things": [
                        {"name": "TV", "picture": 2, "x": 0.5, "distance_m": 3, "confidence": 0.9},
                        {"name": "plant", "picture": 1, "x": 0.25, "distance_m": 1.5, "confidence": 0.2},   # unsure
                        {"name": "door", "picture": 9, "x": 0.5, "distance_m": 2}]})])                      # bad picture
    r = asyncio.run(S.Scanner(Brain()).scan(wide=False))
    assert [t["name"] for t in r["things"]] == ["tv"]
    assert odo.places["tv"]["x"] == pytest.approx(3.0) and abs(odo.places["tv"]["y"]) < 1e-6
    assert "tv (3.0 m, ahead)" in S.Scanner.describe(r)



def test_things_can_come_back_as_text():
    assert S._things_from_text('Sure! {"things": [{"name": "lamp", "picture": 1, "x": 0.2, "distance_m": 2}]}')[0]["name"] == "lamp"
    assert S._things_from_text("nothing here") == []
