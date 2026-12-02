"""Beni's real dimensions, from the official Open-Beni model (MIT, github.com/Mondo-Robotics/Open-Beni).

Read off the MJCF (assets/beni.xml) base collision box and the body meshes, in metres, in Beni's own frame:
+x forward (where the depth camera and the face are), +y left, +z up, origin at Beni's centre on the ground
between the wheels. One place so the planner (beni/nav.py), the map and the 3D view (app/web) all agree on how
big Beni is and where its sensors sit, instead of each carrying its own guessed numbers.

Before Open-Beni these were guesses; the model confirmed them close (the planner's 0.16 m hard radius ≈ the real
0.133 m enclosing circle plus a safety margin, and its 0.07 m front offset is exactly the depth camera's +x),
so this module is mostly a grounding and a single source of truth, not a big change to how Beni drives.
"""
from __future__ import annotations

import math

# --- body (MJCF base geom half-extents, doubled to full sizes) ---
BODY_LEN = 0.15          # fore-aft (x)
BODY_WIDTH = 0.08        # left-right (y) of the shell
BODY_HEIGHT = 0.07       # (z)

# --- ground footprint (the splayed legs/wheels set the real outline; from the OBJ world-frame bbox) ---
FOOT_FRONT = 0.07        # centre to the front of the body (≈ the camera at +x 0.07)
FOOT_BACK = 0.102        # centre to the back
FOOT_HALF_WIDTH = 0.086  # centre to the widest point (across the legs)

# --- wheels ---
WHEEL_RADIUS = 0.038
WHEEL_HALF_WIDTH = 0.0105
WHEEL_TRACK = 0.096      # between the two wheel centres (±0.048 hip track)

# --- head / sensors ---
HEAD_YAW_MAX = 5.20      # rad, ±; ≈ ±298°, nearly a full turn either way (Beni looks with its head, not its body)
CAM_FORWARD = 0.07       # depth camera, centre to lens along +x
CAM_UP = 0.03

# The circle that encloses Beni's footprint, for planning Beni as a point with a radius (A* in nav.py).
ROBOT_RADIUS = math.hypot(FOOT_BACK, FOOT_HALF_WIDTH)   # ≈ 0.133 m


def footprint() -> dict:
    """The numbers the app needs to draw Beni to scale on the map (metres, Beni's frame)."""
    return {
        "radius": round(ROBOT_RADIUS, 3),
        "front": FOOT_FRONT,
        "back": FOOT_BACK,
        "half_width": FOOT_HALF_WIDTH,
        "wheel_radius": WHEEL_RADIUS,
        "wheel_track": WHEEL_TRACK,
    }
