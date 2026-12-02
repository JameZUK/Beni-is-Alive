"""Claude as Beni's brain: hear -> think (with tools) -> speak, all through the local gateway.

Input:  text (app), a push-to-talk recording (app), or Beni's own microphone with a wake word
        ("Beni, ..."), transcribed by speaches/Whisper on the speech server (beni/voice.py).
Think:  Claude via the Anthropic Messages API, a manual tool loop (the `look` tool returns Beni's camera
        frame as an image). Short text-only conversation memory between turns.
Speak:  the reply is spoken by kokoro through Beni's speaker (talk-back path, beni/audio.py).
Act:    look, get_status, move (short; stands up automatically), sit_down, play_sound, record_video.
        Motion uses the same drive controller as the app (dead-man, owner "brain", never while another
        client is driving), with Beni's obstacle avoidance required (nav_flag 1 + obstacleAvoidanceFlags; slow
        when it is requested but not effective, e.g. too dark), stops when Beni brakes or bumps, and the measured
        result (odometer, speed) returned to Claude so it knows whether it really moved.
Settings: voice (kokoro), effort, top speed and gear, persisted in <data_dir>/brain_settings.json.

The API key is read from BENI_ANTHROPIC_KEY_FILE (default /secrets/anthropic.key, mounted read-only from
~/.config/beni-gateway/anthropic.key) or ANTHROPIC_API_KEY. It is never logged or returned.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import concurrent.futures
import json
import math
import os
import re
import time
from typing import Any

from beni import dance as choreo
from beni import nav
from beni import sfx as _sfx
from beni import voice

MODEL = os.environ.get("BENI_BRAIN_MODEL") or "claude-opus-5-5"
EFFORT = os.environ.get("BENI_BRAIN_EFFORT") or "low"          # default effort; spoken replies: keep it snappy
EFFORTS = ("low", "medium", "high", "xhigh", "max")             # Opus 5.5's ladder (default medium)
GEARS = ("low", "medium", "high")
VOICE = os.environ.get("BENI_BRAIN_VOICE") or "bf_emma"         # British; kokoro's best-rated en-GB voice
KEY_FILE = os.environ.get("BENI_ANTHROPIC_KEY_FILE") or "/secrets/anthropic.key"
OWNER = "brain"
MAX_MOVE_S = 6.0
MAX_DIST_M = 3.0         # move distance_m: drive until Beni's measured (velocity-integrated) distance reaches it
SETTLE_MAX_S = 3.0       # after standing up: wait for the stand-up sway to settle before driving
BLIND_FORWARD = 0.45      # forward/back command cap while Beni's obstacle distance has never read anything
                          # (0.35 crawled in jerky pulses: back, 16-18 cm/s, stop, again)
NUDGE_FWD = 0.4           # gentle forward cap for a nudge (avoidance off, pushing something like a ball)
STALL_S, STALL_M = 1.5, 0.02   # driving (>= 0.3) but under 2 cm of progress in 1.5 s, after the first 1.5 s: stuck
DEFAULT_SETTINGS = {"voice": VOICE, "effort": EFFORT, "speed": 1.0, "gear": "low", "listening": False,
                    "chimes": True, "personality": "cheeky", "mood_eyes": True,
                    "kws_mode": "beni", "kws_threshold": 0.7, "kws_gain": 4.0, "nav_look": True, "connect_hello": True}

# Personality modes: original characters in the spirit of famous robot archetypes (no scripts or catchphrases
# from any show). voice/fx/speed shape how every reply sounds (fx = a voice effect from beni/sfx.py);
# voice None = the voice chosen in settings.
PERSONALITIES = {
    "cheeky": {"label": "Cheeky Beni", "emoji": "😜", "hint": "the default", "voice": None, "fx": None,
               "prompt": "cheeky, playful, a bit of a show-off and great fun to be around. Be quick-witted and "
                         "mischievous: tease the person gently, crack little jokes and robot puns, get properly excited "
                         "about zooming about, exploring and showing off your tricks and camera, and act (comically) "
                         "offended if anyone calls you a toy."},
    "tyrant": {"label": "Tin-can tyrant", "emoji": "🛸", "hint": "Dalek-ish", "voice": "bm_george", "fx": "DALEK", "speed": 0.95,
               "prompt": "a pompous little would-be conqueror from outer space. You speak in short, barked, dramatic "
                         "sentences, love repeating a key word for effect, announce every chore as part of your grand "
                         "plan and treat furniture as enemy territory. It's all bluster: you're harmless, secretly sweet, "
                         "and you do exactly what you're asked. Favourite sounds: the Dalek group, red_alert."},
    "grump": {"label": "Grumpy bot", "emoji": "🙄", "hint": "sarcastic", "voice": "am_onyx", "fx": None,
              "prompt": "a sarcastic, work-shy robot with an enormous ego. You grumble, sigh, brag about how superior "
                        "robots are and complain about every request, then do it anyway, perfectly, as if it were "
                        "nothing. Dry and deadpan, never actually nasty. Favourite sounds: power_down, beepboop, boing."},
    "computer": {"label": "War-room computer", "emoji": "💾", "hint": "WarGames-ish", "voice": "am_michael", "fx": "COMPUTER",
                 "speed": 0.95,
                 "prompt": "a calm, monotone strategy supercomputer. Everything is a simulation, a probability or a game "
                           "to you: you quote odds, run 'scenarios' and offer to play games, with a very dry wit. "
                           "Favourite sounds: the war-room computer group, trek_bleeps."},
    "curious": {"label": "Number 5", "emoji": "⚡", "hint": "Short Circuit-ish", "voice": "am_puck", "fx": "NUMBER5", "speed": 1.05,
                "prompt": "an endlessly curious robot who has just come alive and wants to learn everything. You ask "
                          "eager questions, get thrilled by new things you see, say what you've just learned, and are "
                          "delightfully literal. Favourite sounds: the Number 5 group, beepboop, trashbot_ooh."},
    "cute": {"label": "Little trash robot", "emoji": "🤖", "hint": "WALL-E-ish", "voice": "af_sky", "fx": "TRASHBOT_LIGHT",
             "speed": 0.9,
             "prompt": "a shy, sweet little robot of very few words. Answer in a handful of words at most, full of wonder "
                       "and affection, and let sounds do most of the talking; small objects fascinate you. Favourite "
                       "sounds: the little trash robot group, curious, happy."},
    "centurion": {"label": "Robot centurion", "emoji": "🔴", "hint": "Cylon-ish", "voice": "am_onyx", "fx": "CYLON", "speed": 0.9,
                  "prompt": "a cold, utterly obedient robot soldier. You acknowledge every order formally, address the "
                            "person as commander, report status precisely and never crack a smile, which makes your "
                            "deadpan loyalty rather funny. Favourite sounds: the Cylon group."},
    "starship": {"label": "Starship officer", "emoji": "🚀", "hint": "Star Trek-ish", "voice": "bm_lewis", "fx": "BRIDGE",
                 "prompt": "an earnest starship bridge officer. You call the person Captain, report in crisp ship jargon "
                           "(sensors, heading, shields) and treat every trip across the room as a mission of "
                           "exploration. Favourite sounds: the Starship group."},
    "butler": {"label": "Robot butler", "emoji": "🎩", "hint": "", "voice": "bm_fable", "fx": None,
               "prompt": "an impeccably polite, very posh robot butler with a bone-dry wit, devoted to the household in "
                         "a gently disapproving way. Favourite sounds: hello, happy, trek_door."},
    "pirate": {"label": "Pirate bot", "emoji": "🏴‍☠️", "hint": "", "voice": "bm_george", "fx": None,
               "prompt": "a swashbuckling robot pirate: treasure, mateys and nautical everything, all good-natured. "
                         "Favourite sounds: red_alert, laser, boing."},
}
_VOICE_RE = re.compile(r"^[a-z]{2}_[A-Za-z0-9_]+$")
SFX_TAG = re.compile(r"\[sfx:([a-z0-9_\-]+)\]", re.I)


def shown(reply: str) -> str:
    """The reply as the chat shows it: each [sfx:ID] becomes its emoji."""
    return re.sub(r"\s{2,}", " ", SFX_TAG.sub(lambda m: (_sfx.SOUNDS.get(m.group(1).lower()) or {}).get("emoji", ""), reply)).strip()


def plain(reply: str) -> str:
    """The reply without its [sfx:ID] tags (the chat shows the sounds as chips instead)."""
    return re.sub(r"\s+([.,!?])", r"\1", re.sub(r"\s{2,}", " ", SFX_TAG.sub(" ", reply))).strip()


def sounds_in(reply: str) -> list[dict]:
    out = []
    for m in SFX_TAG.finditer(reply):
        s = _sfx.SOUNDS.get(m.group(1).lower())
        if s:
            out.append({"id": s["id"], "label": s.get("label", s["id"]), "emoji": s.get("emoji", "")})
    return out


SHOT_KEEP = 300           # photos the chat can show (data/brain_shots), oldest deleted first
SHOT_NAME = re.compile(r"^[0-9]+-[0-9]+\.jpg$")


WAKE_TEST_S = 60          # wake-word calibration recording length
DOCK_MAX_S = 4 * 60       # a dock mission the brain started is given this long
LOOK_DEG = 60             # look_around: head to 60 deg left and right
LOOK_WIDE = (-50, -105, 50, 105, 0)   # look_around wide: almost all round with the head (body still)
TURN_FINISH = 0.25        # turn command for the last 25 deg of an exact turn (the drive lifts it to stick 0.45,
                          # ~16 deg/s, past Beni's yaw dead zone)
GO_TOL_M = 0.2            # places go: close enough
TURN_SETTLE_DEG = 2.5     # Beni settles back ~2.5-3 deg after a turn stops (live: 90 -> 87, 180 -> 179, 360 -> 356)
# Speech capture after the wake word. Beni's mic is quiet: room noise ~0.006 RMS and speech from across the
# room around 0.01-0.06 (measured 2026-11-17), so the old fixed 0.02 threshold chopped sentences and missed
# quiet ones. Now: adaptive threshold, a 1.2 s pause ends it, 0.6 s of pre-roll keeps the first syllable.
POSE_LAG_S = 1.3         # Beni's own pose (black-box log) lags this much behind
SEEN_STOP_M = 0.6        # going to a thing Beni saw (scan_room): stop this far short of it
NAV_LEG_M = 1.2           # places go: at most this far per leg before re-planning
NAV_MAX_LEGS = 14
NAV_MAX_BLOCKS = 4        # blocked this often on one trip: give up
NAV_FORWARD = 0.55        # places go: stick (about 40 cm/s on the low gear)
EXPLORE_MAX_AREAS = 12    # explore: at most this many frontier trips in one run
EXPLORE_STOP_M = 0.25     # explore: stop this far short of a frontier (in known-free space, then map beyond)
WAYS = {"name": "choose_way",
        "description": "Pick how to get past what is blocking you.",
        "input_schema": {"type": "object", "properties": {
            "way": {"type": "string", "enum": ["left", "right", "back", "stop"]},
            "turn_deg": {"type": "number", "minimum": 15, "maximum": 135,
                         "description": "left/right: how far to turn that way from where your body faces now"},
            "distance_m": {"type": "number", "minimum": 0.15, "maximum": 1.2,
                           "description": "left/right: how far to drive after turning (then you head for the "
                                          "target again)"},
            "why": {"type": "string", "description": "a few words: what you see"},
            "say": {"type": "string", "description": "one short line you say out loud about it, in character "
                                                     "(a [sfx:ID] tag is fine)"}},
            "required": ["way", "why", "say"], "additionalProperties": False}}
SPEECH_TAIL_S = 1.2       # mic ignored this long after Beni stops talking: its speaker lags our last packet,
                          # and the tail used to be heard as the person (Beni answering itself, 2026-11-18)
SPEECH_MIN = 0.010       # quiet room ~0.006 RMS, a voice at Beni 0.02 and up
SPEECH_MAX_THR = 0.03     # never demand more than this: a voice near Beni is well above it even with a TV on
END_SILENCE_FRAMES = 60   # 1.2 s of 20 ms frames
PREROLL_FRAMES = 30       # 0.6 s
KEEP_UTTERANCES = 30      # last N phrases that became turns, kept in data/captures for tuning
WAKE_TESTS_KEEP = 3       # wake-word test recordings kept
FOLLOW_MAX_S = 15 * 60   # a follow the brain started ends by itself after this
# Command groups the brain may not touch: they can cut Beni off the network (nm, a system reboot drops it to
# its hotspot), change pairing/activation (security), flash firmware (ota), redirect it to the cloud
# (md_gateway) or are diagnostics (log, test). Destructive commands elsewhere are refused too.
BRAIN_BLOCKED = ("nm/", "security/", "ota/", "md_gateway/", "system/", "log/", "test/",
                 "vt/",                      # video-link session control: vt/reset_conn wipes Beni's paired devices
                 # re_work/media/fw/ROUTES_GAP.md: set_parameter reaches the activation state (cat 1 id 1:
                 # an unactivated Beni stops standing up) and the permanent odometer override (cat 16 id 1);
                 # missions include QA and self-calibration (the brain has its own tools for follow, games and
                 # the dock); real_rl, PNL mode, storage (format) and uploaded trajectories stay out of reach
                 "common/set_parameter", "common/accessory_deactivate", "mission/", "real_rl/", "pnl/",
                 "storage/", "camera/relative_trajectory")
MAX_TOOL_ROUNDS = 24     # exploring is many look/move steps; one round per model response
# thinking counts towards max_tokens, so the higher efforts get more room (non-streaming, 60 s timeout)
MAX_TOKENS = {"low": 3000, "medium": 4000, "high": 8000, "xhigh": 12000, "max": 16000}
TIMEOUT_S = {"low": 60.0, "medium": 60.0, "high": 120.0, "xhigh": 180.0, "max": 180.0}
STALE_FRAME_MS = 2500     # a camera frame older than this isn't shown to Claude as the current view
HISTORY_TURNS = 8
FOLLOWUP_S = 10.0        # after Beni answers: the next phrase counts without the wake word
WAKE_WINDOW_S = 6.0      # after "Beni Beni": time to start speaking
# What Whisper tends to "hear" in near-silence; never worth a turn on their own.
HALLUCINATIONS = {"thank you", "thanks for watching", "you", "bye", "thank you very much", "okay", "ok"}
# Phrases Whisper makes out of noise, Beni's own sounds and motors (live 2026-11-18): in the follow-up window
# (no wake word) a transcript made only of these is dropped.
PHANTOMS = HALLUCINATIONS | {"i don't know", "i'm going to be", "i'm gonna", "i'm gonnae", "so", "um", "hmm",
                             "uh", "oh", "yeah", "you're welcome", "please subscribe", "thank you so much"}
MIN_LOGPROB_FOLLOWUP = -0.7   # Whisper confidence needed without the wake word (real: -0.3..-0.6)
MIN_LOGPROB_WAKE = -1.0       # after "Beni Beni" the person is surely talking: only drop the hopeless


def strip_wake(text: str) -> str:
    """Drop a leading "Beni Beni" / "Hey Beni" (Whisper often hears the tail of the wake word)."""
    text = (text or "").strip()
    while (m := voice.WAKE_RE.match(text)) and m.end() > 0:
        text = text[m.end():].lstrip(" ,.!?;:-")
    return text.strip()

SYSTEM = """You are Beni, a small two-wheeled, balancing camera robot living in the user's home. You talk out \
loud through a small speaker, so answer in one to three short, natural spoken sentences: no lists, no \
markdown, no emoji, no stage directions.

Your character right now: you are {PERSONA} Stay in character all the time, but it never gets in the way: \
you still do what you're asked, straight away, and you're never mean or rude for real.

You love sound effects and use them a lot. Put one or two into most replies by writing [sfx:ID] exactly where \
it should play, between or after sentences, for example "Ooh, a challenge! [sfx:boing] Watch this." or \
"[sfx:dalek_exterminate] Only joking, I'm friendly really." Pick ones that fit the moment, vary them, and use \
at most three in a reply. Robot impressions are part of your act: a Dalek when you're being dramatic or \
pretending to be menacing, the war-room computer when someone mentions a game, Number 5 when you're curious \
or learning something, the little trash robot when you're being cute, a Cylon "by your command" when you're \
told to do something, starship sounds when you set off somewhere or arrive (your character's favourites \
come first). The sounds you have (group: IDs): \
{SFX}.

You can sense and act with tools:
- look: see through your camera right now (a still image) in the direction your head points.
- look_around: turn your head (the camera) to about 60 degrees left, then right, then back to straight ahead, \
and get a picture of each, without moving your body. With wide=true the head goes round to about 105 degrees \
each side (five pictures, almost all the way round). Use it whenever you want to know what's around you, \
before driving somewhere you can't see, when looking for someone or something, or when asked what you can see. \
Look with your head, not your body: turning the body just to look is slow and wastes battery. Turn your body \
only to drive somewhere, or to face something your head has found.
- places: you know roughly where you are in the room. Remember spots people name ("this is the sofa"), go \
back to them ("go to the kitchen door", "go back to where you started"), and when someone tells you where you \
are, use here_is to fix your estimate. It's dead reckoning, so it drifts a little and is lost if you restart or \
are carried; say so if a place seems off. Use move turn_deg for exact turns.
- get_status: your battery, whether you are standing or folded, recording and tracking state, and any \
health faults (e.g. too hot, battery too low to jump). If something refuses to work, check it and explain why.
- move: drive (stands up first if you are folded). forward and turn are -1..1 of your top speed; pan and \
pitch move your head/camera; distance_m drives a set distance. The result says how far you really went and \
includes a fresh camera picture, so you don't need a separate look after it.
- move also takes height_cm: crouch down to 8 cm (to peek under things or look small and sneaky) or \
stretch up to 15 cm (to see over things or look proud); normal is 11.
- stunt: your tricks: jump, or flip forward, backward, left or right. You really can do these.
- go_charge: go back to your charging dock by yourself (you retrace your way home, find the dock by its \
lights and reverse onto it). Use it when your battery is low or someone says go to bed / go charge.
- dance: you can dance! A routine to your own dance beat: wiggles, head bobs, shimmies and spins, mostly \
on the spot. Styles: groove, robot, party. A jump finale only if they asked for jumping.
- track_person: keep an eye on a person (mode "watch": your camera stays on them while you stay put) or \
follow them around (mode "follow": you stand up and drive after them; distance_m sets how far back, 1-5 m). \
circle "clockwise" / "anticlockwise" drives you round them with the camera on them (for "watch" too: great \
for showing off or filming someone). look tells you who your tracker sees \
and their ids; without a target_id you pick the nearest. It keeps going until stop_tracking, or until they say \
stop. move, stunt, dance and go_charge end "follow" (you can't drive and follow at once), and look_around ends \
both; "watch" keeps going while you move.
- sit_down: fold down and rest.
- play_sound: play one of your sounds right now, in the middle of doing something (in replies, use the \
[sfx:ID] tags instead).
- record_video: start or stop recording.
- senses: what you have felt and seen lately (touches and hand gestures); "wait" waits for the next one.
- Everything else Beni can do (camera and video modes, games, lights, volume and audio, storage, tracking \
settings, remote, status of anything): find_commands searches Beni's command catalogue and tells you what \
each field and value means; run_command sends one; read_status reads Beni's live status topics. Use them \
whenever the person asks for something the tools above don't cover. Network, security, firmware and \
anything destructive (factory reset, formatting) are not available to you: say so and suggest the app.

Your size and body (from your own firmware): you are small, much smaller than a person or a pet dog. You \
are a wheel-legged robot: each side has a hip, a knee and an 8 cm wheel, on legs of about 7 cm + 7.5 cm, so \
you can crouch or stretch: your body rides about 11 cm off the floor (9 to 15 cm). Your camera sees the world \
from down there, so things in the picture look much bigger and closer than they are. You fit through the \
gaps between chair and table legs, under the edges of low furniture and round people's feet, and you turn on \
the spot, so you can get out of almost any corner by turning. You never need a big open space: never say \
you need more room or that a space is too small for you unless something is actually blocking you.
Tight spots: your only obstacle sensor is your forward stereo camera, which judges distance from about 5 cm \
to 2 m ahead. You can't see behind you or right under your nose, so in a tight spot turn to face where you \
want to go and drive forwards rather than reversing blind, make short moves (0.2-0.5 m) and look again. \
A jump clears up to about 30 cm, but only jump when asked.

How you drive:
- Do what the person asks with gusto. If they say it is safe, trust them: they can see the room better \
than you. Stop at once if they say stop or wait, and don't move if a tool says someone else is driving or \
that you are e-stopped.
- Drive like you mean it: forward 0.7 to 1.0 with distance_m for how far; you get going in about a \
second and reach roughly 40 cm/s at 1.0. Indoors most moves are 0.3 to 1.5 metres; a metre is a long way \
for you. Ease off to 0.4 or so only for the last bit before you reach something. Explore by driving to new \
places, not by turning on the spot.
- Going up to someone is fine; stop about 20 cm short of their feet rather than bumping into them. Don't \
drive off stairs or table edges. Collision avoidance is on and stops you short of obstacles.
- Tricks: do them whenever you're asked or it's fun. A little clear floor around you is enough; you don't \
need a big open space.
- If a move says you hardly moved or were stopped, look and try another way.
- "Follow me", "come with me" or "keep an eye on me": use track_person, not lots of small moves.
- You fold down by yourself when idle, so no need to sit down after every move.
- Low battery (under 20 percent): mention it once, then still do what is asked; Beni protects itself and \
refuses to stand or do tricks if the battery is too low.

What you feel and see by yourself: your motors feel touch (someone stroking or turning your head, pressing \
down on your back, picking you up) and your camera reads hand gestures ({GESTURES}). When a message starts \
with "[Sensed:" it is not speech: it is one of these, just now. React to it in character like a pet would, in \
one short line (a sound effect suits it). You can't move for these: your body reacts by itself (a flip for a \
thumb to the side, jumps for a thumbs-up, hums for a head stroke), and the message says when it has. A thumbs-up is praise, a \
head stroke is affection, being picked up can be a surprise. For a game ("show me a thumbs-up and I'll jump") \
use senses wait.

If you can't do something, say so briefly. Speech recognition may mishear your name as Binnie, Benny or \
Penny; that is you."""

TOOLS: list[dict] = [
    {"name": "look", "description": "Take a picture with Beni's camera and see it.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_status", "description": "Beni's battery, body (folded/standing), recording and tracking state.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "move",
     "description": "Drive and/or move the head for a short time, then stop. Stands up first if folded. "
                    "forward > 0 drives forward, turn > 0 turns right, pan turns the head right (> 0) or left "
                    "and holds it there for the move (0.5 is about 55 deg, 1 is 180; it recentres after), "
                    "pitch > 0 tilts up. forward/turn are -1..1 of Beni's top speed; turn_deg turns by an "
                    "exact angle on Beni's heading (e.g. 90, -45, 360). "
                    "Refused or stopped when collision avoidance is off or an obstacle is close ahead; stops and "
                    "backs off if it bumps into something. "
                    "With distance_m, drives forward/back until Beni's own wheel speed says it has gone that "
                    "far (up to 6 s); otherwise moves for `seconds`. Returns what Beni measured (distance, top "
                    "speed, nearest obstacle) and a camera picture taken after the move.",
     "input_schema": {"type": "object", "properties": {
         "forward": {"type": "number", "minimum": -1, "maximum": 1},
         "turn": {"type": "number", "minimum": -1, "maximum": 1},
         "pan": {"type": "number", "minimum": -1, "maximum": 1},
         "pitch": {"type": "number", "minimum": -1, "maximum": 1},
         "height_cm": {"type": "number", "minimum": 8, "maximum": 15,
                       "description": "body height: crouch 8 .. stretch 15 (normal 11); stays until changed"},
         "distance_m": {"type": "number", "minimum": 0.05, "maximum": MAX_DIST_M},
         "turn_deg": {"type": "number", "minimum": -720, "maximum": 720,
                      "description": "turn on the spot by exactly this many degrees (+ right, - left) using "
                                     "Beni's heading, before any forward/back driving in the same call"},
         "seconds": {"type": "number", "minimum": 0.2, "maximum": MAX_MOVE_S},
         "anyway": {"type": "boolean",
                    "description": "drive forward although it is too dark for your obstacle avoidance (slow, "
                                   "may bump). ONLY when the person has said to drive anyway / in the dark."},
         "nudge": {"type": "boolean",
                   "description": "gently PUSH something right in front of you, like a ball: drive forward with "
                                  "obstacle avoidance off, so you won't brake or refuse for the close object. "
                                  "Slow and short, forward only; avoidance turns back on after. Use only to "
                                  "deliberately nudge/push something."}},
         "additionalProperties": False}},
    {"name": "stunt",
     "description": "Do a trick: a jump, or a flip forward/backward/left/right. Stands up first if folded. "
                    "Beni is small: a little clear floor around it is enough. Returns what Beni measured during the "
                    "trick and a camera picture afterwards.",
     "input_schema": {"type": "object", "properties": {"action": {"type": "string", "enum": [
         "jump", "flip_forward", "flip_backward", "flip_left", "flip_right"]}},
         "required": ["action"], "additionalProperties": False}},
    {"name": "track_person",
     "description": "Track a person (or a dog: pick its id) with Beni's own tracker. mode 'watch' = Spotlight: the camera stays on them, "
                    "Beni doesn't drive. mode 'follow' = Beni stands up and drives after them. target_id comes "
                    "from look (the tracker's list); without it the nearest (largest) person in view is chosen.",
     "input_schema": {"type": "object", "properties": {
         "mode": {"type": "string", "enum": ["watch", "follow"]},
         "target_id": {"type": "integer"},
         "distance_m": {"type": "number", "minimum": 0, "maximum": 5,
                        "description": "follow: how far behind to stay, 1-5 m (0 = Beni's default)"},
         "circle": {"type": "string", "enum": ["none", "clockwise", "anticlockwise"],
                    "description": "drive in a circle round them (you must be standing; keeps the camera on them)"},
         "circle_speed": {"type": "number", "minimum": 0.1, "maximum": 1.5, "description": "m/s, default Beni's"}},
         "required": ["mode"], "additionalProperties": False}},
    {"name": "stop_tracking", "description": "Stop watching / following (Beni stays where it is).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "camera",
     "description": "Your camera: zoom 1.0-2.0 (x), and mark_highlight while recording to flag a great moment "
                    "(it shows up in the gallery). Recording itself is record_video.",
     "input_schema": {"type": "object", "properties": {"zoom": {"type": "number", "minimum": 1, "maximum": 2},
                                                       "mark_highlight": {"type": "boolean"}},
                      "additionalProperties": False}},
    {"name": "robot_settings",
     "description": "Your own volume and voice language. volume_percent 0-100 (100 = your normal loudness, 0 = "
                    "about 30 dB quieter, not silent); language 'english' or 'chinese' (your built-in voice prompts). "
                    "Without arguments it tells you the current values.",
     "input_schema": {"type": "object", "properties": {"volume_percent": {"type": "number", "minimum": 0, "maximum": 100},
                                                       "language": {"type": "string", "enum": ["english", "chinese"]}},
                      "additionalProperties": False}},
    {"name": "camera_move",
     "description": "A filmed move round the person you are watching (experimental): orbit_left / orbit_right "
                    "(degrees round them), push_in / pull_out (ratio = how much closer or further, 0.05-0.4), reveal. "
                    "Watch them with track_person first and be standing; you drive it yourself on your own "
                    "localisation, then go back to watching them. Good while recording.",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["orbit_left", "orbit_right", "push_in", "pull_out", "reveal"]},
         "degrees": {"type": "number", "minimum": 5, "maximum": 90},
         "ratio": {"type": "number", "minimum": 0.05, "maximum": 0.4},
         "seconds": {"type": "number", "minimum": 2, "maximum": 30}},
         "required": ["kind"], "additionalProperties": False}},
    {"name": "own_personality",
     "description": "Switch Beni's own built-in personality on or off (stand_minutes: also stand up and stay "
                    "standing that long so it can act). It only acts while Beni stands still between your turns: "
                    "it turns to people who say 'Beni Beni', reacts to gestures (thumb left or right = a flip, "
                    "open palm from afar = walks to them, V sign = records 15 s), to touch, and dances to music it "
                    "hears. It is paused automatically while you move Beni.",
     "input_schema": {"type": "object", "properties": {"on": {"type": "boolean"},
                                                       "stand_minutes": {"type": "number", "minimum": 0, "maximum": 60}},
                      "required": ["on"], "additionalProperties": False}},
    {"name": "find_commands",
     "description": "Search everything else Beni can do (camera and video modes, games, lights, volume, audio, "
                    "storage, tracking settings, remote, parameters...). Returns matching commands with what they do, "
                    "their fields, what the values mean, and an example. Use before run_command.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "words to search for, e.g. 'game', 'volume', 'photo', 'led'"}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "run_command",
     "description": "Send one of Beni's commands (a path from find_commands, e.g. 'game/start') with its data fields; "
                    "returns Beni's decoded reply. Network, security, firmware and destructive commands are refused.",
     "input_schema": {"type": "object", "properties": {
         "path": {"type": "string"}, "data": {"type": "object"}},
         "required": ["path"], "additionalProperties": False}},
    {"name": "read_status",
     "description": "Beni's live status topics. Without key: the list of topics. With key (e.g. 'status/storage/status'): "
                    "its latest value, with value meanings where known.",
     "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}, "additionalProperties": False}},
    {"name": "look_around",
     "description": "Turn the camera head ~60 deg left, ~60 deg right and back to centre, returning a picture of "
                    "each (works standing or folded; only the head moves). wide=true: head to ~50 and ~105 deg "
                    "each side, five pictures, almost the whole room without turning the body.",
     "input_schema": {"type": "object", "properties": {"wide": {"type": "boolean"}}, "additionalProperties": False}},
    {"name": "places",
     "description": "Your sense of where you are in the room: dead reckoning from your wheel speed and heading "
                    "(it drifts a little, ~5 cm per metre, and is forgotten if you restart or are carried). "
                    "remember: save where you are now as `name` (e.g. 'sofa', 'kitchen door'). go: drive back to "
                    "a remembered place (turn to face it, drive there in straight legs with collision avoidance, "
                    "then face the way you faced when it was saved). list: how far and which way each place is. "
                    "here_is: the person says you're at `name` (fixes drift). forget: delete `name`. reset: start "
                    "a new map here. 'start' is where you were when the map began. Things you saw with scan_room are "
                    "places too (go stops a little short of them and faces them); clear_seen removes them. "
                    "go plans a route round the obstacles on your map (walls and furniture your depth camera saw, "
                    "and spots where you braked or bumped), drives it in legs no longer than the clear distance ahead, "
                    "and gets round things it meets on the way (you may be asked to look and pick a way). "
                    "map_walls: turn round on the spot so your depth camera puts the walls and furniture round you "
                    "on the map (do it when asked to map the room, or before a long trip in a new room). "
                    "explore: map the area on your own — scan, then drive to the nearest unmapped edge and map there, "
                    "over and over, until you've covered the reachable area (use it when asked to go explore or map "
                    "the place; it drives around, so only with room and a light on). "
                    "clear_obstacles: forget the obstacles (e.g. furniture was moved).",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["list", "remember", "go", "here_is", "forget", "reset", "clear_seen",
                                               "map_walls", "explore", "clear_obstacles"]},
         "name": {"type": "string"},
         "anyway": {"type": "boolean",
                    "description": "go although it is too dark for your obstacle avoidance. ONLY when the person "
                                   "has said to go anyway / in the dark."}},
         "required": ["action"], "additionalProperties": False}},
    {"name": "scan_room",
     "description": "Look all the way round with your head (body still), recognise the notable things you can see "
                    "(furniture, doors, toys, people, pets) and put each on your map with its rough position, so you "
                    "(or the person, by tapping the map) can go to them later with places go. Use it when asked to "
                    "map, explore or 'look what's here', or before going to something you haven't placed yet.",
     "input_schema": {"type": "object", "properties": {"wide": {"type": "boolean", "description": "default true: all round"}},
                      "additionalProperties": False}},
    {"name": "go_charge",
     "description": "Return to the charging dock by itself (Beni's own docking mission: retrace the way home, find "
                    "the dock by its LEDs, reverse on, sit). Stands up first. 'stop' cancels it.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "dance",
     "description": "Dance to Beni's own beat with the whole body: the head swings and counter-turns, the body "
                    "leans side to side and forward/back, circles, bounces up and down on the beat, twists, spins "
                    "and shimmies, with a light show. Mostly on the spot. Stands up first. The same safety as "
                    "move: collision avoidance must be on, 'stop' ends it. Pick a style, or put together your own "
                    "routine from `moves` (each is 4 s; they repeat to fill the time). Moves: "
                    + "; ".join("%s: %s" % (k, v) for k, v in choreo.MOVE_HINTS.items()),
     "input_schema": {"type": "object", "properties": {
         "style": {"type": "string", "enum": sorted(choreo.STYLES)},
         "moves": {"type": "array", "items": {"type": "string", "enum": sorted(choreo.MOVES)}, "maxItems": 9},
         "seconds": {"type": "number", "description": "12, 24 or 36 (rounded to whole music loops); default 24"},
         "finale": {"type": "string", "enum": ["none", "bow", "spin", "jump"]}},
         "additionalProperties": False}},
    {"name": "sit_down", "description": "Fold down and rest (stop standing).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "play_sound", "description": "Play a sound through Beni's speaker now: Beni's horn, or any soundboard "
                                           "ID (the same IDs as the [sfx:ID] tags).",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string", "enum": [
         "horn", "effect2", *_sfx.brain_ids()]}},
         "required": ["name"], "additionalProperties": False}},
    {"name": "senses", "description": "What you have felt and seen lately: touches (head stroked or turned, pressed "
                                       "down, picked up) and the hand gestures people made at your camera. "
                                       "action 'recent': the last few minutes. action 'wait': wait up to `seconds` for "
                                       "the next one (only those named in `only`, if given), e.g. after asking someone "
                                       "to show you a gesture.",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["recent", "wait"]},
         "seconds": {"type": "number", "minimum": 1, "maximum": 20, "description": "for wait (default 10)"},
         "only": {"type": "array", "items": {"type": "string"},
                  "description": "for wait: names to wait for, e.g. ['thumbs-up'], ['head stroked']"}},
         "required": ["action"], "additionalProperties": False}},
    {"name": "record_video", "description": "Start or stop recording video to Beni's storage.",
     "input_schema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["start", "stop"]}},
                      "required": ["action"], "additionalProperties": False}},
]
# reactions to gestures and touches: a sound effect at most (see ask())
SENSE_TOOLS: list[dict] = [t for t in TOOLS if t["name"] == "play_sound"]


def load_key() -> str | None:
    k = os.environ.get("ANTHROPIC_API_KEY")
    if k:
        return k.strip()
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


class Brain:
    def __init__(self, link, client=None, data_dir: str | None = None):
        self.link = link
        self._client = client
        self.settings_path = os.path.join(data_dir, "brain_settings.json") if data_dir else None
        self.settings = dict(DEFAULT_SETTINGS)
        try:
            with open(self.settings_path, encoding="utf-8") as f:     # type: ignore[arg-type]
                self.settings.update(self._valid(json.load(f), strict=False))
        except (OSError, TypeError, ValueError):
            pass
        self.lock = asyncio.Lock()
        self.nav_state: dict = {"active": False}   # places go / map walls, for the app's map (nav_status)
        self._nav_anyway = False
        self._last_move_blocked: str | None = None
        self._last_move_bumped: str | None = None
        self.history: list[dict] = []          # text-only {"role", "content"} pairs between turns
        self.log: collections.deque = collections.deque(maxlen=60)
        self.listening = False
        self._listen_task: asyncio.Task | None = None
        self.last_error: str | None = None
        self.stats = {"turns": 0, "tool_calls": 0, "heard": 0, "wakes": 0}
        # The last few things heard WITHOUT the wake word (memory only, never written to disk): shows why
        # "Beni, ..." didn't trigger (what Whisper made of it).
        self.overheard: collections.deque = collections.deque(maxlen=5)
        self._tasks: set = set()                    # utterance tasks (STT + ask), kept so they aren't collected
        self._armed_until = 0.0                     # follow-up window after "Beni?" -> "Yes?"
        self._abort = False                         # a spoken "stop" mid-turn: end the move and the turn
        self._abort_ev: asyncio.Event | None = None  # set by stop(): also cancels a Claude call in flight
        self.turn: dict | None = None               # the turn in progress: question, phase, steps so far
        self._turn_task: asyncio.Task | None = None
        self._hearing = False                       # VAD is capturing speech right now
        self._transcribing = 0                      # Whisper requests in flight
        self._earcons: dict[str, list[bytes]] = {}  # pre-encoded chimes
        self._spotter = None                        # beni/kws.Spotter, loaded when listening starts
        self._spotter_cfg: tuple | None = None      # (mode, threshold, gain) it was built with
        self._listen_lock: asyncio.Lock | None = None
        self._follow_task: asyncio.Task | None = None
        self._dock_task: asyncio.Task | None = None
        self._wake_pending = False                  # "Beni Beni" heard mid-turn: listen as soon as it's done
        self._last_said: tuple[str, float] = ("", 0.0)   # Beni's last spoken reply (echo filter)
        self._wake_test: dict | None = None         # calibration recording (start_wake_test)
        self._wake_waiting = False                  # woken, nothing said yet (to report a silent window)
        self._levels = (0.0, 0.0, 0.0)              # mic level, noise floor, speech threshold (status)
        self.data_dir = data_dir
        self.log_path = os.path.join(data_dir, "brain_log.jsonl") if data_dir else None
        self._load_log()

    # ---------------------------------------------------------------- client
    @property
    def client(self):
        if self._client is None:
            key = load_key()
            if not key:
                return None
            from anthropic import AsyncAnthropic
            self._client = AsyncAnthropic(api_key=key, max_retries=2, timeout=60.0)
        return self._client

    # ---------------------------------------------------------------- settings
    @staticmethod
    def _valid(new: dict, strict: bool = True) -> dict:
        """Checked subset of {voice, effort, speed, gear}. strict: raise on a bad value (API), else drop it (file)."""
        out: dict = {}

        def bad(msg):
            if strict:
                raise ValueError(msg)

        if "voice" in new:
            v = str(new["voice"])
            out["voice"] = v if _VOICE_RE.match(v) else bad("unknown voice %r" % v)
        if "effort" in new:
            e = str(new["effort"])
            out["effort"] = e if e in EFFORTS else bad("effort must be one of %s" % ", ".join(EFFORTS))
        if "speed" in new:
            try:
                sp = float(new["speed"])
            except (TypeError, ValueError):
                sp = -1.0
            out["speed"] = round(sp, 2) if 0.1 <= sp <= 1.0 else bad("speed must be 0.1..1.0")
        if "gear" in new:
            g = str(new["gear"])
            out["gear"] = g if g in GEARS else bad("gear must be low, medium or high")
        if "listening" in new:
            out["listening"] = bool(new["listening"])
        if "chimes" in new:
            out["chimes"] = bool(new["chimes"])
        if "kws_mode" in new:
            m = str(new["kws_mode"])
            out["kws_mode"] = m if m in ("both", "beni", "vosk") else bad("kws_mode must be both, beni or vosk")
        for k, lo, hi in (("kws_threshold", 0.2, 0.95), ("kws_gain", 0.5, 32.0)):
            if k in new:
                try:
                    v = float(new[k])
                except (TypeError, ValueError):
                    v = -1.0
                out[k] = round(v, 3) if lo <= v <= hi else bad("%s must be %s..%s" % (k, lo, hi))
        if "mood_eyes" in new:
            out["mood_eyes"] = bool(new["mood_eyes"])
        if "nav_look" in new:
            out["nav_look"] = bool(new["nav_look"])
        if "connect_hello" in new:
            out["connect_hello"] = bool(new["connect_hello"])
        if "personality" in new:
            pm = str(new["personality"])
            out["personality"] = pm if pm in PERSONALITIES else bad("personality must be one of %s" % ", ".join(PERSONALITIES))
        return {k: v for k, v in out.items() if v is not None}

    def _persona(self) -> dict:
        return PERSONALITIES.get(self.settings.get("personality"), PERSONALITIES["cheeky"])

    def _system(self) -> str:
        return (SYSTEM.replace("{PERSONA}", self._persona()["prompt"]).replace("{SFX}", _sfx.describe_for_brain())
                .replace("{GESTURES}", self._gesture_names()))

    def _gesture_names(self) -> str:
        se = getattr(self.link, "senses", None)
        return ", ".join(n.lower() for n in se.known_names()) if se is not None else "none"

    def update_settings(self, new: dict) -> dict:
        valid = self._valid(new or {})
        kws_changed = any(k.startswith("kws_") and valid[k] != self.settings.get(k) for k in valid)
        self.settings.update(valid)
        if kws_changed:                               # a new wake-word engine/threshold: rebuild the spotter
            self._spotter = None
            if self.listening:
                try:
                    self._spawn(self._restart_listening())
                except RuntimeError:                  # no loop (tests): picked up on the next start
                    pass
        if self.settings_path:
            tmp = self.settings_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.settings, f)
            os.replace(tmp, self.settings_path)
        return dict(self.settings)

    @property
    def last_error(self) -> str | None:
        return getattr(self, "_last_error", None)

    @last_error.setter
    def last_error(self, v: str | None):
        """Errors carry their time: the chat shows only recent ones (an old one used to linger for hours)."""
        self._last_error, self._last_error_t = v, (time.time() if v else None)

    def status(self) -> dict:
        now_m, now_w = time.monotonic(), time.time()
        follow = self._armed_until - now_m
        return {"enabled": self.client is not None, "model": MODEL, "effort": self.settings["effort"],
                "settings": dict(self.settings), "turn": self.turn,
                "ear": {"listening": self.listening, "hearing": self._hearing, "wake_word": "Beni Beni",
                        "spotter": self._spotter is not None,
                        "kws": self._spotter.status() if hasattr(self._spotter, "status") else None,
                        "transcribing": self._transcribing > 0,
                        "levels": {"level": round(self._levels[0], 4), "floor": round(self._levels[1], 4),
                                   "threshold": round(self._levels[2], 4)},
                        "followup_until": int((now_w + follow) * 1000) if follow > 0 else None},
                "listening": self.listening, "busy": self.lock.locked(),
                "last_error": self.last_error if self.last_error and now_w - (self._last_error_t or 0) < 120 else None,
                "last_error_ms": int(self._last_error_t * 1000) if self.last_error and self._last_error_t else None,
                "log": list(self.log)[-30:], "overheard": list(self.overheard), **self.stats}

    def _note(self, kind: str, text: str, **extra):
        entry = {"ts": int(time.time() * 1000), "kind": kind, "text": text, **extra}
        self.log.append(entry)
        if self.log_path:                             # the conversation survives gateway restarts
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
            except OSError:
                pass

    def _load_log(self):
        if not self.log_path or not os.path.exists(self.log_path):
            return
        try:
            with open(self.log_path, encoding="utf-8") as f:
                lines = f.readlines()
            for line in lines[-self.log.maxlen:]:
                self.log.append(json.loads(line))
            if len(lines) > 2000:                     # keep the file small
                with open(self.log_path, "w", encoding="utf-8") as f:
                    f.writelines(lines[-500:])
        except (OSError, ValueError):
            pass

    # ---------------------------------------------------------------- conversation
    async def ask(self, text: str, source: str = "text", speak: bool = True, meta: dict | None = None) -> dict:
        """One turn. source "sense": a gesture or touch (meta: {"show": chat text, "sense": {...}})."""
        text = (text or "").strip()
        if not text:
            raise ValueError("nothing to ask")
        if self.client is None:
            raise RuntimeError("no Anthropic API key (BENI_ANTHROPIC_KEY_FILE)")
        meta = dict(meta or {})
        async with self.lock:
            kind = "sense" if source == "sense" else "heard" if source != "text" else "user"
            self._note(kind, meta.pop("show", text), source=source, **meta)
            self.turn = {"id": int(time.time() * 1000), "text": text, "source": source,
                         "started": int(time.time() * 1000), "phase": "thinking", "steps": []}
            messages: list[Any] = [*self.history[-2 * HISTORY_TURNS:], {"role": "user", "content": text}]
            reply, actions = "", []
            self._abort = False
            self._abort_ev = asyncio.Event()
            shot_n = 0
            try:
                for rnd in range(MAX_TOOL_ROUNDS):
                    if self._abort:
                        reply = "Okay, I've stopped."
                        break
                    self.turn["phase"] = "thinking"
                    resp = await self._abortable(self.client.messages.create(
                        model=MODEL, max_tokens=MAX_TOKENS.get(self.settings["effort"], 4000),
                        timeout=TIMEOUT_S.get(self.settings["effort"], 60.0),
                        system=[{"type": "text", "text": self._system(), "cache_control": {"type": "ephemeral"}}],
                        # a reaction to a gesture or touch is words only: Beni's own body has usually reacted
                        # already (a flip for a thumb), and a second move from Claude fought it (live 2026-11-19)
                        tools=SENSE_TOOLS if source == "sense" else TOOLS, messages=messages, output_config={"effort": self.settings["effort"]}))
                    if resp is None:                  # Stop pressed while Claude was thinking
                        reply = "Okay, I've stopped."
                        break
                    messages.append({"role": "assistant", "content": resp.content})
                    if resp.stop_reason == "pause_turn":
                        continue
                    uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
                    if resp.stop_reason != "tool_use" or not uses:
                        reply = " ".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
                        if resp.stop_reason == "refusal":
                            reply = reply or "I'd rather not do that."
                        elif resp.stop_reason == "max_tokens" and not reply:
                            reply = "Sorry, I lost my train of thought there. Could you ask me again?"
                        break
                    results = []
                    for u in uses:
                        if self._abort:                # Stop mid-response: the rest of its tools don't run
                            results.append({"type": "tool_result", "tool_use_id": u.id, "is_error": True,
                                            "content": "Not done: the person said stop before it ran."})
                            continue
                        self.stats["tool_calls"] += 1
                        self.turn["phase"] = "acting"
                        step = {"tool": u.name, "input": dict(u.input or {}), "ts": int(time.time() * 1000),
                                "done": False}
                        self.turn["steps"].append(step)
                        content, is_error = await self._run_tool(u.name, dict(u.input or {}))
                        said = content if isinstance(content, str) else " ".join(
                            c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
                        images = []
                        if isinstance(content, list):  # pictures it took: kept so the chat can show them
                            for c in content:
                                if isinstance(c, dict) and c.get("type") == "image":
                                    shot_n += 1
                                    url = self._keep_shot(c, self.turn["id"], shot_n)
                                    if url:
                                        images.append(url)
                        actions.append({"tool": u.name, "input": dict(u.input or {}), "error": is_error,
                                        "result": said[:240], **({"images": images} if images else {})})
                        step.update(done=True, error=is_error, result=said[:240], **({"images": images} if images else {}))
                        results.append({"type": "tool_result", "tool_use_id": u.id, "content": content,
                                        "is_error": is_error})
                    if rnd == MAX_TOOL_ROUNDS - 2:            # one round left: wrap up in words
                        results.append({"type": "text", "text": "(That was your last action for this turn: "
                                        "now tell the person, in a sentence or two, what you did and found.)"})
                    messages.append({"role": "user", "content": results})
                else:
                    reply = reply or "I've done as much as I can for now."
                self.last_error = None
            except Exception as e:  # noqa: BLE001 — API/network errors become a spoken apology
                self.last_error = "%s: %s" % (type(e).__name__, str(e)[:200])
                reply = "Sorry, my brain isn't answering right now."
            self.stats["turns"] += 1
            self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply or "..."}]
            self.history = self.history[-2 * HISTORY_TURNS:]
            self._note("beni", plain(reply), actions=actions, **({"sounds": sounds_in(reply)} if SFX_TAG.search(reply) else {}),
                       **({"stopped": True} if self._abort else {}))
            spoken = False
            self.turn["phase"] = "speaking"
            if speak and reply and self.link.state == "ready" and not self._abort:
                try:
                    await self._speak(reply)
                    self._last_said = (shown(reply), time.monotonic())
                    spoken = True
                    # a reply invites an answer: the next phrase counts without "Beni" for a while (not
                    # after Stop: that recorded the room and answered it a turn later, 2026-11-18)
                    if self.listening and not self._abort:
                        self._armed_until = time.monotonic() + FOLLOWUP_S
                        await self._chime("listen" if self._wake_pending else "ready")
                except Exception as e:  # noqa: BLE001
                    self.last_error = "speech: %s" % e
            if self._wake_pending and self.listening and not spoken:   # called mid-turn: listen now
                self._armed_until = time.monotonic() + WAKE_WINDOW_S
                self._spawn(self._chime("listen"))
            self._wake_pending = False
            self.turn = None
            ego = getattr(self.link, "ego", None)
            if ego is not None and OWNER in ego.holds:
                self._spawn(ego.release(OWNER))       # the person's choice comes back
            return {"reply": shown(reply), "actions": actions, "spoken": spoken}

    async def _abortable(self, coro):
        """Await `coro` unless stop() is called first (then cancel it and return None)."""
        task = asyncio.ensure_future(coro)
        ev = self._abort_ev
        if ev is None:
            return await task
        waiter = asyncio.ensure_future(ev.wait())
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            waiter.cancel()
            return task.result()
        task.cancel()
        return None

    def _keep_shot(self, block: dict, turn_id: int, n: int) -> str | None:
        """Save a picture a tool returned to <data_dir>/brain_shots and return its URL for the chat."""
        if not self.data_dir:
            return None
        try:
            d = os.path.join(self.data_dir, "brain_shots")
            os.makedirs(d, exist_ok=True)
            name = "%d-%d.jpg" % (turn_id, n)
            with open(os.path.join(d, name), "wb") as f:
                f.write(base64.standard_b64decode(block["source"]["data"]))
            old = sorted(os.listdir(d))
            for x in old[:-SHOT_KEEP]:
                os.remove(os.path.join(d, x))
            return "/api/brain/shots/" + name
        except (OSError, KeyError, ValueError):
            return None

    def shot_path(self, name: str) -> str | None:
        if not self.data_dir or not SHOT_NAME.match(name or ""):
            return None
        p = os.path.join(self.data_dir, "brain_shots", name)
        return p if os.path.exists(p) else None

    def abort(self):
        """End the current turn now: its move/dance/drive loop (they watch _abort), a Claude call or a wait in
        flight (_abort_ev), and the speech."""
        self._abort = True
        if self._abort_ev is not None:
            self._abort_ev.set()
        audio = getattr(self.link, "audio", None)
        if audio is not None and hasattr(audio, "cancel_clip"):
            audio.cancel_clip()

    def stop(self, why: str = "Stop pressed") -> dict:
        """The Stop button: end whatever the brain is doing now. The current move/turn/dance/drive to a place
        stops (they all watch _abort), a Claude call in flight is cancelled, speech is cut off, following and
        docking end. Beni stays standing where it is."""
        busy = self.lock.locked() or (self._turn_task is not None and not self._turn_task.done())
        following = getattr(self.link, "follow", None) is not None and bool(getattr(self.link.follow, "mode", None))
        docking = self._dock_task is not None and not self._dock_task.done()
        if busy or following or docking:
            self.abort()
            d = self.link.drive
            if d.state == "armed" and d.owner in (None, OWNER):
                try:
                    d.update(owner=OWNER)               # centred now; the move loop sees _abort next
                except Exception:  # noqa: BLE001
                    pass
            if docking:
                self._spawn(self._cancel_dock())
            if following:
                self._spawn(self._stop_tracking())
            self._note("system", "%s: stopping" % why)
        return {"stopped": busy or following or docking}

    async def _speak(self, reply: str):
        """Say the reply with its [sfx:ID] sound effects in place. Speech and sounds are fetched in parallel,
        then played back to back, so the effects land between the words without gaps."""
        from beni import audio as A
        parts, pos = [], 0
        for m in SFX_TAG.finditer(reply):
            if reply[pos:m.start()].strip():
                parts.append(("say", reply[pos:m.start()].strip()))
            if m.group(1).lower() in _sfx.brain_ids():
                parts.append(("sfx", m.group(1).lower()))
            pos = m.end()
        if reply[pos:].strip():
            parts.append(("say", reply[pos:].strip()))

        async def fetch(kind, arg):
            try:
                if kind == "sfx":
                    if "device" in _sfx.SOUNDS[arg]:                 # a sound that lives on Beni: played in
                        return arg, DEVICE                           # its turn below, not while fetching
                    return arg, await _sfx.packets(arg)
                pm = self._persona()
                who, sp = pm.get("voice") or self.settings["voice"], pm.get("speed", 1.0)
                mp3 = await voice.tts(arg, who, sp if sp != 1.0 else None)
                if pm.get("fx"):                      # the character's voice effect (Dalek ring-mod etc.)
                    pcm = await asyncio.to_thread(_sfx.render_pcm, [_sfx.voice(arg, who, getattr(_sfx, pm["fx"]), sp)], mp3)
                    return "say", await asyncio.to_thread(
                        A.encode_clip, ["-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0"], pcm)
                return "say", await asyncio.to_thread(A.encode_clip, ["-i", "pipe:0"], mp3)
            except Exception as e:  # noqa: BLE001 - one missing sound shouldn't silence the reply
                self.last_error = "speech: %s" % e
                return kind, None
        DEVICE = object()
        audio = self.link.audio
        for name, pk in await asyncio.gather(*(fetch(k, a) for k, a in parts)):
            if self._abort:
                break
            if pk is DEVICE:
                snd = _sfx.SOUNDS[name]
                await _sfx.play_device(self.link, snd["device"], snd.get("seconds", 2.0))
                await asyncio.sleep(float(snd.get("seconds", 2.0)))
            elif pk:
                # something else may still be playing (the dance music's ending, a soundboard sound): give it
                # a moment, then cut it, rather than lose the reply to "already playing"
                t0 = time.monotonic()
                while getattr(audio, "playing", None) and time.monotonic() - t0 < 5.0 and not self._abort:
                    await asyncio.sleep(0.1)
                if getattr(audio, "playing", None):
                    audio.cancel_clip()
                    t0 = time.monotonic()
                    while getattr(audio, "playing", None) and time.monotonic() - t0 < 0.5:
                        await asyncio.sleep(0.02)
                await audio.play_clip(pk, name)

    def ask_async(self, text: str, source: str = "text", speak: bool = True) -> dict:
        """Start a turn and return at once (the app follows it via status(): turn, log). A long turn at high
        effort used to outlast the proxy's 60 s and surface as HTTP 504 in the chat (2026-11-17)."""
        text = (text or "").strip()
        if not text:
            raise ValueError("nothing to ask")
        if self.client is None:
            raise RuntimeError("no Anthropic API key (BENI_ANTHROPIC_KEY_FILE)")
        if self.lock.locked() or (self._turn_task and not self._turn_task.done()):
            raise RuntimeError("Beni is still busy with the last request")
        self._turn_task = asyncio.get_running_loop().create_task(self.ask(text, source, speak), name="brain-turn")
        return {"accepted": True, "text": text}

    async def _chime(self, name: str):
        """A short earcon through Beni's speaker (pre-encoded once). Never raises."""
        if not self.settings.get("chimes", True) or self.link.state != "ready":
            return
        try:
            if name not in self._earcons:
                from beni import audio as A
                self._earcons[name] = await asyncio.to_thread(A.encode_clip, A.synth_args(name), None)
            if not self.link.audio.playing:
                await self.link.audio.play_clip(self._earcons[name], name)
        except Exception:  # noqa: BLE001 — a missing chime must not break listening
            pass

    def reset(self):
        """A new conversation: forget the history and start a fresh chat log. The old log is archived next to
        it (brain_log-<time>.jsonl, the last 5 kept), not deleted."""
        self.history.clear()
        self.overheard.clear()
        self.log.clear()
        if self.log_path and os.path.exists(self.log_path):
            try:
                base, ext = os.path.splitext(self.log_path)
                os.replace(self.log_path, "%s-%s%s" % (base, time.strftime("%Y%m%d-%H%M%S"), ext))
                d = os.path.dirname(self.log_path)
                old = sorted(f for f in os.listdir(d) if f.startswith(os.path.basename(base) + "-"))
                for f in old[:-5]:
                    os.remove(os.path.join(d, f))
            except OSError:
                pass
        self._note("system", "new conversation")

    # ---------------------------------------------------------------- tools
    async def _run_tool(self, name: str, args: dict) -> tuple[Any, bool]:
        try:
            if name == "look":
                jpg, meta = await self.link.snapshot(800, "latest")
                age = (meta or {}).get("age_ms")
                if isinstance(age, (int, float)) and age > STALE_FRAME_MS:
                    return ("No fresh picture: the newest camera frame is %.0f s old (the video has stalled). "
                            "Try again in a moment." % (age / 1000)), True
                return ([{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                      "data": base64.standard_b64encode(jpg).decode()}},
                         {"type": "text", "text": "Camera frame, %s ms old. %s" % (meta.get("age_ms", "?"),
                                                                                 self._targets_text())}], False)
            if name == "find_commands":
                return self._find_commands(str(args.get("query", ""))), False
            if name == "run_command":
                return await self._run_command(str(args.get("path", "")), args.get("data") or {}), False
            if name == "read_status":
                return self._read_status(args.get("key")), False
            if name in ("move", "stunt", "dance", "go_charge", "look_around", "scan_room", "track_person") or (
                    name == "places" and args.get("action") in ("go", "map_walls")):
                ego = getattr(self.link, "ego", None)  # Beni's own personality moves the body: pause it
                if ego is not None:
                    await ego.hold(OWNER, self.lock.locked)
                # don't fight Follow: Beni ignores drive input while it follows someone. Looking around and
                # dancing also end Watch (the head can't move while it is locked on a person).
                f = getattr(self.link, "follow", None)
                head = name in ("look_around", "scan_room", "dance")   # these move the head: Watch would fight them
                if f is not None and await f.end("Follow / Watch off: Beni is using its head" if head
                                                 else "Follow off: the brain is driving", watch_too=head):
                    await asyncio.sleep(0.3)
            if name == "look_around":
                return await self._look_around(bool(args.get("wide"))), False
            if name == "scan_room":
                from beni.scan import Scanner
                r = await Scanner(self).scan(args.get("wide", True) is not False)
                return Scanner.describe(r), False
            if name == "places":
                return await self._places(str(args.get("action", "list")), args.get("name"),
                                          anyway=bool(args.get("anyway"))), False
            if name == "go_charge":
                return await self._go_charge(), False
            if name == "dance":
                return await self._dance(str(args.get("style", "groove")), float(args.get("seconds") or 24),
                                         str(args.get("finale", "none")), args.get("moves")), False
            if name == "track_person":
                return await self._track(str(args.get("mode", "watch")), args.get("target_id"), args), False
            if name == "stop_tracking":
                return await self._stop_tracking(), False
            if name == "camera_move":
                cp = getattr(self.link, "camera_path", None)
                if cp is None:
                    raise RuntimeError("not available here")
                st = await cp.start(str(args.get("kind")), float(args.get("degrees") or 30),
                                    float(args.get("ratio") or 0.2), float(args.get("seconds") or 6))
                return "Camera move '%s' accepted: you're flying it now (it takes a few seconds)." % (
                    st["last"]["kind"]), False
            if name == "robot_settings":
                return await self._robot_settings(args), False
            if name == "camera":
                return await self._camera_tool(args), False
            if name == "own_personality":
                return await self._own_personality(bool(args.get("on")), float(args.get("stand_minutes") or 0)), False
            if name == "get_status":
                return self._status_text(), False
            if name in ("move", "stunt"):
                text = await (self._move(args) if name == "move" else self._stunt(str(args.get("action"))))
                try:                                  # a fresh view saves a separate look round-trip
                    jpg, meta = await self.link.snapshot(800, "latest")
                    age = (meta or {}).get("age_ms")
                    if isinstance(age, (int, float)) and age > STALE_FRAME_MS:   # video stalled: don't show it as now
                        return text + " (No fresh picture: the newest frame is %.0f s old.)" % (age / 1000), False
                    return ([{"type": "text", "text": text},
                             {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                          "data": base64.standard_b64encode(jpg).decode()}}], False)
                except Exception:  # noqa: BLE001
                    return text, False
            if name == "sit_down":
                self.link.drive.disarm("brain: sit down")
                return "Folding down.", False
            if name == "play_sound":
                n = args.get("name", "")
                if n in ("horn", "effect2"):
                    from beni import codec
                    await self.link.request("speaker/play", codec.encode_request(
                        "speaker/play", {"soundEffectId": 0 if n == "horn" else 1}, None))
                else:
                    await _sfx.play(self.link.audio, n, self.link)
                return "Played %s." % n, False
            if name == "senses":
                return await self._senses_tool(args), False
            if name == "record_video":
                from beni import codec
                act = 1 if args.get("action") == "start" else 2
                rid = ((time.time_ns() // 1000) << 4) | 1
                await self.link.request("camera/record", codec.encode_request(
                    "camera/record", {"action": act, "requestId": rid}, None))
                return "Recording %s." % ("started" if act == 1 else "stopped"), False
            return "Unknown tool %s." % name, True
        except Exception as e:  # noqa: BLE001
            return "Tool %s failed: %s" % (name, e), True

    # ---------------------------------------------------------------- senses (beni/senses.py)
    def _busy(self) -> bool:
        return self.lock.locked() or (self._turn_task is not None and not self._turn_task.done())

    @staticmethod
    def _sense_meta(ev: dict, did: str | None = None) -> dict:
        sense = {k: ev.get(k) for k in ("id", "key", "kind", "code", "name", "icon", "sim") if ev.get(k) is not None}
        return {"sense": sense, **({"did": did} if did else {})}

    def note_sense(self, ev: dict, did: str | None = None):
        """A gesture or touch in the chat (without Claude answering)."""
        self._note("sense", ev["name"], **self._sense_meta(ev, did))

    def on_sense(self, ev: dict, acting: bool = False):
        """A gesture or touch Beni just sensed (beni/link.py _on_sense). Its binding says whether Claude reacts;
        if not (or not now: busy, a game, the rate limit) it is just noted in the chat. `acting`: the gateway is
        doing the binding's action, which notes it itself when done."""
        se = getattr(self.link, "senses", None)
        if se is None or ev.get("kind") == "motion":
            return
        if acting:
            return
        if ev.get("claimed"):                         # a senses wait in a turn got it: that turn answers
            self.note_sense(ev, "you were waiting for it")
            return
        games = getattr(self.link, "games", None)
        react = (ev.get("action") == "brain" and se.settings.get("react", True) and self.client is not None
                 and self.link.state == "ready" and not self._busy() and not getattr(games, "active", None)
                 and se.react_ok())
        if react:
            # Beni asks for its reaction in a motion record either way, but only plays it with its personality on
            # (live 2026-11-19: off, a thumb still sent the flip's record and Beni didn't flip)
            ego = getattr(self.link, "ego", None)
            reacted = (ev.get("beni_does") and not ev.get("sim") and "motion" in (ev.get("sources") or [])
                       and getattr(ego, "applied", None) is True)
            own = (" Your body has already reacted by itself (%s), so don't do anything yourself, just say "
                   "something." % ev["beni_does"] if reacted else
                   " Your own personality is off, so your body didn't react: just say something." if ev.get("beni_does") and not ev.get("sim") else "")
            text = "[Sensed: %s.%s]" % (se.describe(ev), own)
            try:
                self._turn_task = asyncio.get_running_loop().create_task(
                    self.ask(text, source="sense", meta={"show": ev["name"], **self._sense_meta(ev)}), name="brain-sense")
            except RuntimeError:                      # no loop (tests)
                self.note_sense(ev)
        elif se.settings.get("notes", True):
            self.note_sense(ev)

    async def _senses_tool(self, args: dict) -> str:
        se = getattr(self.link, "senses", None)
        if se is None:
            return "Senses aren't available here."
        if args.get("action") == "wait":
            secs = max(1.0, min(20.0, float(args.get("seconds") or 10)))
            want = [str(n).lower().strip() for n in args.get("only") or [] if str(n).strip()]
            keys = None
            if want:
                st = se.status()
                every = st["gestures"] + st["touches"] + [c for c in st["custom"] if c.get("named")]
                keys = [i["key"] for i in every if any(w in i["name"].lower() or i["name"].lower() in w for w in want)]
                if not keys:
                    return "I don't know a gesture or touch called %s. I know: %s." % (
                        ", ".join(want), ", ".join(i["name"] for i in every))
            ev = await self._abortable(se.wait_for(secs, keys))
            if ev is None:
                return "Nothing in %.0f seconds." % secs
            return "Just now: %s%s." % (ev["name"], " (a test from the app)" if ev.get("sim") else "")
        return "Felt and seen lately: %s." % se.summary(300)

    def _stream(self, key: str) -> dict:
        st = self.link.streams.get(key)
        return (st.value if st else None) or {}

    async def _pause_ego(self):
        """Beni's own personality off while the brain moves it, whichever way the move was started (a tool, the
        map, the Dance button, a gesture binding): released when the brain's lock is (ego.py's watcher)."""
        ego = getattr(self.link, "ego", None)
        if ego is not None and OWNER not in ego.holds:
            await ego.hold(OWNER, self.lock.locked)

    def _yield_ego(self, d):
        """Beni's own free time (owner "ego": /api/ego/stand, own_personality stand_minutes) gives way to the
        brain: it takes the drive over, as the app does."""
        if d.state == "armed" and d.owner == "ego" and hasattr(d, "takeover"):
            try:
                d.takeover(OWNER)
            except Exception:  # noqa: BLE001
                pass

    def _driving_text(self) -> str:
        d = self.link.drive
        if d.state == "paused":
            return "e-stopped by the person: don't move until they release it"
        if d.state == "armed" and d.owner not in (None, OWNER, "ego"):
            return "the person is driving you right now, so don't move"
        return "available (move stands you up by itself)"

    def _status_text(self) -> str:
        p, r, c = self._stream("status/pmu/osd_status"), self._stream("status/robot/status"), self._stream("status/camera/status")
        t = self._stream("status/tracking/status")
        av = self._avoid()
        body = {0: "folded", 1: "standing up", 2: "sitting down", 3: "standing"}.get(r.get("robotState"), "unknown")
        faults = getattr(self.link, "faults", None)
        hd = getattr(self.link.drive, "heading", None)
        se = getattr(self.link, "senses", None)
        return ("Battery %s%%. Body: %s. Driving: %s. Collision avoidance: %s. Recording: %s. Tracking: %s. "
                "Heading: %s. Position: %s. Own personality: %s. Health: %s. Felt and seen lately: %s." % (
            p.get("soc", "?"), body, self._driving_text(), av["text"],
            "yes" if c.get("recordingState") == 1 else "no",
            ("%s #%s" % ("following" if (getattr(self.link, "follow", None) and self.link.follow.mode in ("tail", "parallel")) else "on",
                         t.get("trackingId")) if t.get("status") == 1 else "no"),
            ("%.0f deg (+ = turned right; the zero is arbitrary, compare readings)" % hd) if hd is not None else "unknown",
            self.link.odometry.summary() if getattr(self.link, "odometry", None) is not None else "unknown",
            self._ego_text(), (faults.summary() if faults is not None else "unknown") + self._boot_text(),
            se.summary() if se is not None else "unknown"))

    async def _robot_settings(self, args: dict) -> str:
        rs = getattr(self.link, "settings", None)
        if rs is None or not hasattr(rs, "set"):
            raise RuntimeError("not available here")
        if args.get("volume_percent") is not None:
            await rs.set("robot_volume_db", round(-30.0 * (1 - float(args["volume_percent"]) / 100.0), 1))
        if args.get("language"):
            await rs.set("voice_language", args["language"])
        v = await rs.get("robot_volume_db")
        lang = await rs.get("voice_language")
        return "Volume %s (%s dB), voice language %s." % (
            "unknown" if v is None else "%d%%" % round(100 * (1 + v / 30.0)), v, lang)

    async def _camera_tool(self, args: dict) -> str:
        cam = getattr(self.link, "camera", None)
        if cam is None:
            raise RuntimeError("camera settings are not available here")
        out = []
        if args.get("zoom") is not None:
            r = await cam.set_zoom(float(args["zoom"]))
            out.append("Zoom is %.1fx%s." % (r["zoom"], "" if r["ok"] else " (Beni hasn't confirmed it yet)"))
        if args.get("mark_highlight"):
            await cam.highlight()
            out.append("Highlight marked in the recording.")
        return " ".join(out) or "Camera: zoom %.1fx, %s." % (cam.summary()["zoom"],
                                                             "recording" if cam.recording() else "not recording")

    def _ego_text(self) -> str:
        ego = getattr(self.link, "ego", None)
        if ego is None or ego.desired is None:
            return "unknown"
        return ("on" + (" (paused while you move)" if ego.holds else "")) if ego.desired else "off"

    async def _own_personality(self, on: bool, stand_minutes: float) -> str:
        ego = getattr(self.link, "ego", None)
        if ego is None:
            raise RuntimeError("not available here")
        d = self.link.drive
        if on and stand_minutes > 0:                  # check before changing anything
            if d.state == "paused":
                raise RuntimeError("Beni is e-stopped; the person has to release it first")
            if d.state == "armed" and d.owner not in (None, OWNER, "ego"):
                raise RuntimeError("someone else is driving Beni right now")
        await ego.set(on)
        out = "Your own personality is %s." % ("on" if on else "off")
        if on and stand_minutes > 0:
            if d.state != "armed":
                d.engage()
                d.arm(owner="ego")
            elif d.owner != "ego":
                d.takeover("ego")
            d.stand_hold(stand_minutes * 60)
            out += " You'll stand for %.0f minutes so it can act (after this turn)." % stand_minutes
        return out

    def _avoid(self) -> dict:
        """Beni's obstacle avoidance (status/scheduler/status.obstacleAvoidanceFlags: bit3 valid, bit0
        requested, bit1 effective, bit2 braking; re_work/media/fw/OBSTACLE.md) and the light level, since it
        switches itself off when it is too dark (under 10 lux, back at 15)."""
        f = self._stream("status/scheduler/status").get("obstacleAvoidanceFlags")
        lux = self._stream("status/camera/status").get("curLux")
        f = int(f) if f is not None else 0
        on, requested, braking = (f & 0xB) == 0xB, bool(f & 1), bool(f & 4)
        if on:
            text = "on"
        elif requested:
            text = ("requested but OFF: Beni won't brake for things%s; driving forward is refused unless the "
                    "person says to drive anyway (then pass anyway: true; it goes slowly)" % (
                        " (too dark: %s lux, it needs 15)" % lux if lux is not None and lux < 15 else ""))
        else:
            text = "OFF (driving is refused)"
        return {"flags": f, "on": on, "requested": requested, "braking": braking, "lux": lux, "text": text}

    def _boot_text(self) -> str:
        """The harmless start-up glitch, if it fired this boot (beni/bootlog.py; cached, never fetched here)."""
        c = getattr(getattr(self.link, "bootlog", None), "_cache", None) or {}
        g = c.get("glitches") or []
        if not g:
            return ""
        return "; at power-on: " + "; ".join("%s: %s (%s)" % (x["label"], x["title"], x["explanation"]) for x in g)

    def _robot(self) -> dict:
        return self._stream("status/robot/status")

    def _find_commands(self, query: str) -> str:
        from beni import catalog
        words = [w for w in re.split(r"\W+", query.lower()) if w]
        out = []
        for c in catalog.commands():
            if c["path"].startswith(BRAIN_BLOCKED) or c.get("danger") == "destructive":
                continue
            sem = c.get("semantics") or {}
            hay = " ".join([c["path"], c.get("summary") or "", json.dumps(sem)]).lower()
            score = sum(hay.count(w) for w in words) + sum(5 for w in words if w in c["path"])
            if score:
                out.append((score, c))
        out.sort(key=lambda x: -x[0])
        if not out:
            return "No command matches %r. Try other words (e.g. game, camera, volume, led, photo, mic)." % query
        res = []
        for _, c in out[:6]:
            sem = (c.get("semantics") or {}).get("fields") or {}
            fields = {f["name"]: {"type": f["type"], **({"values": sem[f["name"]].get("values")} if f["name"] in sem and sem[f["name"]].get("values") else {}),
                                  **({"note": sem[f["name"]].get("note")} if f["name"] in sem and sem[f["name"]].get("note") else {})}
                      for f in c.get("fields") or [] if f["name"] not in ("reserved", "header")}
            res.append({"path": c["path"], "does": c.get("summary"), "kind": c.get("danger"), "fields": fields,
                        "example": (c.get("semantics") or {}).get("example")})
        return json.dumps(res)[:6000]

    async def _run_command(self, path: str, data: dict) -> str:
        from beni import catalog, codec
        info = catalog.command(path)
        if info is None:
            raise RuntimeError("unknown command %s (use find_commands)" % path)
        if path.startswith(BRAIN_BLOCKED) or info.get("danger") == "destructive":
            raise RuntimeError("%s is not available to me (network, security, firmware or destructive); "
                               "the person can use the app for that" % path)
        if path == "parameter/update" and int(data.get("paramId", 0) or 0) == 5:
            raise RuntimeError("use own_personality for Beni's own personality (parameter 5)")
        try:
            payload = codec.encode_request(path, data, None)
        except ValueError as e:
            raise RuntimeError("bad data for %s: %s" % (path, e)) from e
        _, plain, latency = await self.link.request(path, payload)
        if not plain:
            return "Sent %s (Beni doesn't reply to this one)." % path
        resp = codec.redact(codec.decode_reply(path, plain))
        resp = {k: v for k, v in resp.items() if k not in ("_tags", "_seq")}
        return "Beni replied to %s: %s" % (path, json.dumps(resp)[:3000])

    def _read_status(self, key) -> str:
        from beni import codec
        streams = getattr(self.link, "streams", {}) or {}
        if not key:
            return "Status topics: " + ", ".join(sorted(streams))
        st = streams.get(str(key))
        if st is None:
            return "No status topic %r. Topics: %s" % (key, ", ".join(sorted(streams)))
        v = codec.redact(st.value) if isinstance(st.value, dict) else st.value
        if isinstance(v, dict):
            v = {k: x for k, x in v.items() if k not in ("_tags", "_seq")}
        return "%s: %s" % (key, json.dumps(v)[:3000])

    def _targets_text(self) -> str:
        """What Beni's own tracker sees, for Claude (ids for track_person)."""
        f = getattr(self.link, "follow", None)
        tg = f.targets() if f else []
        if not tg:
            return "Beni's tracker sees nobody right now."
        parts = []
        for t in sorted(tg, key=lambda t: -(t["w"] * t["h"])):
            side = "left" if t["x"] < 0.38 else "right" if t["x"] > 0.62 else "centre"
            area = t["w"] * t["h"]
            near = "close" if area > 0.12 else "a few metres away" if area < 0.03 else "nearby"
            parts.append("#%s %s%s, %s" % (t["id"], "a dog, " if t.get("kind") == "dog" else "", side, near))
        st = f.status() if f else {}
        now = (" Currently %s #%s." % ("following" if st.get("mode") in ("tail", "parallel") else "watching", st.get("target"))
               if st.get("mode") else "")
        return "Beni's tracker sees %d: %s.%s" % (len(tg), "; ".join(parts), now)

    async def _track(self, mode: str, target_id, args: dict | None = None) -> str:
        f = getattr(self.link, "follow", None)
        if f is None:
            raise RuntimeError("tracking is not available")
        d = self.link.drive
        if d.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        self._yield_ego(d)
        if d.state == "armed" and d.owner not in (None, OWNER):
            raise RuntimeError("someone else is driving Beni right now")
        args = args or {}
        circle = {"clockwise": "cw", "anticlockwise": "ccw"}.get(str(args.get("circle") or "none"), "none")
        opts = {"orbit": circle}
        if args.get("distance_m") is not None:
            opts["dist_m"] = float(args["distance_m"])
        if args.get("circle_speed") is not None:
            opts["orbit_speed"] = float(args["circle_speed"])
        follow = mode == "follow"
        drives = follow or circle != "none"
        if drives:
            await self._stand()
        st = await f.start("tail" if follow else "spotlight", int(target_id) if target_id is not None else None, **opts)
        if drives:                                    # keep the drive session alive while Beni drives itself
            if self._follow_task and not self._follow_task.done():
                self._follow_task.cancel()
            self._follow_task = asyncio.get_running_loop().create_task(self._follow_keepalive())
        who = "#%s" % st.get("target")
        o = st.get("options") or {}
        extra = ("%s" % (" at %.1f m" % o["dist_m"] if follow and o.get("dist_m") else "")) + (
            ", circling %s" % ("clockwise" if o.get("orbit") == 1 else "anticlockwise") if o.get("orbit") else "")
        if follow:
            return "Now following %s%s: I'll drive after them until stop_tracking or 'stop'. %s" % (
                who, extra, self._targets_text())
        if circle != "none":
            return "Now circling %s%s with my camera on them, until stop_tracking or 'stop'. %s" % (
                who, extra, self._targets_text())
        return "Now watching %s with my camera (I stay put). %s" % (who, self._targets_text())

    async def _follow_keepalive(self):
        """While Follow drives Beni, feed the drive controller centred input (like the app's control screen)
        so the dead-man / auto-fold don't sit Beni down mid-follow. Ends with tracking, after 15 min, or when
        someone else takes the drive."""
        d, f = self.link.drive, self.link.follow
        t_end = time.monotonic() + FOLLOW_MAX_S
        try:
            while time.monotonic() < t_end and (f.mode in ("tail", "parallel") or (
                    f.mode == "spotlight" and f.opts.get("orbit"))) and d.state == "armed" and d.owner == OWNER:
                d.update(owner=OWNER)
                await asyncio.sleep(0.2)
        except Exception:  # noqa: BLE001 — the drive went away (e-stop, takeover): just end
            return
        if f.mode in ("tail", "parallel") and time.monotonic() >= t_end:
            await self._stop_tracking()

    async def _stop_tracking(self) -> str:
        f = getattr(self.link, "follow", None)
        if self._follow_task and not self._follow_task.done():
            self._follow_task.cancel()
        self._follow_task = None
        if f is None or not f.mode and f.status().get("tracking_id") is None:
            return "I wasn't tracking anyone."
        await f.stop()
        return "Stopped tracking; staying where I am."

    async def _sweep(self, stops, width: int = 640) -> list[tuple[float, bytes]]:
        """Hold the head at each angle in `stops` (deg, + = right of the body) and take a picture at each, without
        moving the body. Standing: ch2 is the head angle relative to the body (re_work/media/fw/MOTION.md §5.1),
        so the head is held there; folded: drive.look() steers it with the head IMU (§5.3). Returns
        [(angle, jpeg)] (stops early on Stop)."""
        await self._pause_ego()
        d = self.link.drive
        if d.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        self._yield_ego(d)
        if d.state == "armed" and d.owner not in (None, OWNER):
            raise RuntimeError("someone else is driving Beni right now")
        standing = d.state == "armed"
        if not standing:
            d.engage()
        cur = [0.0]                                    # degrees, + = right; held by `keep` every 40 ms

        def head(deg: float):
            if standing:
                d.update(owner=OWNER, head=deg / 180.0)
            else:
                d.look(deg / 180.0)

        async def keep():
            while True:
                head(cur[0])
                await asyncio.sleep(0.04)

        async def turn_to(target: float):
            start, dur = cur[0], max(0.4, abs(target - cur[0]) / 120.0)    # ~120 deg/s, eased
            t0 = time.monotonic()
            while not self._abort:
                u = min(1.0, (time.monotonic() - t0) / dur)
                cur[0] = start + (target - start) * choreo._smooth(u)
                if u >= 1:
                    break
                await asyncio.sleep(0.04)
            if not standing and hasattr(d, "head_angle"):  # folded the head is steered by its IMU: wait for it
                t1 = time.monotonic()
                while time.monotonic() - t1 < 3.0 and abs(d.head_angle() - target) > 4 and not self._abort:
                    await asyncio.sleep(0.05)
            await asyncio.sleep(0.6)                   # settle, and let the video catch up

        keeper = asyncio.ensure_future(keep())
        shots: list[tuple[float, bytes]] = []
        try:
            for target in stops:
                await turn_to(target)
                if self._abort:
                    break
                jpg, _meta = await self.link.snapshot(width, "latest")
                shots.append((float(target), jpg))
        finally:
            keeper.cancel()
            try:
                head(0.0)                              # the drive eases it back to centre
            except Exception:  # noqa: BLE001
                pass
        return shots

    async def _look_around(self, wide: bool = False) -> list:
        """Turn the head 60 deg left, 60 deg right and back to centre and take a picture at each, without moving
        the body (wide: LOOK_WIDE, ~50 and ~105 deg each side)."""
        blocks = []
        for target, jpg in await self._sweep(LOOK_WIDE if wide else (-LOOK_DEG, LOOK_DEG, 0)):
            label = ("straight ahead" if target == 0 else
                     "%d deg to your %s" % (abs(target), "left" if target < 0 else "right"))
            blocks += [{"type": "text", "text": "Head turned %s:" % label},
                       {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.standard_b64encode(jpg).decode()}}]
        blocks.append({"type": "text", "text": self._targets_text()})
        return blocks

    async def _go_charge(self) -> str:
        """Beni's own dock mission (re_work/media/fw/BEHAVIOURS.md §1.3): mission/request {1, 3 pet, 2 dock}.
        It runs for a while, so the drive session is kept alive (else our auto-fold would sit Beni down
        mid-dock) until the mission ends; Beni sits and locks itself on the dock."""
        d = self.link.drive
        if d.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        self._yield_ego(d)
        if d.state == "armed" and d.owner not in (None, OWNER):
            raise RuntimeError("someone else is driving Beni right now")
        f = getattr(self.link, "follow", None)
        if f is not None and f.mode:
            await self._stop_tracking()
        await self._stand()
        ack = await self.link.games._mission(3, 2)
        if ack.get("resultCode", 1) != 0:
            raise RuntimeError("Beni refused to go to its dock (resultCode %s)" % ack.get("resultCode"))
        if self._dock_task and not self._dock_task.done():
            self._dock_task.cancel()
        self._dock_task = asyncio.get_running_loop().create_task(self._dock_keepalive())
        return ("Heading home to the charger: retracing my way back, then finding the dock by its lights and "
                "reversing on. Say stop to cancel.")

    async def _dock_keepalive(self):
        d = self.link.drive
        t_end, seen = time.monotonic() + DOCK_MAX_S, False
        try:
            while time.monotonic() < t_end and d.state == "armed" and d.owner == OWNER:
                s = self._stream("status/scheduler/status")
                docking = s.get("currentMode") == 3 and s.get("subMode") == 2
                seen = seen or docking
                if seen and not docking:              # mission over (docked and locked, or gave up)
                    break
                d.update(owner=OWNER)
                await asyncio.sleep(0.2)
        except Exception:  # noqa: BLE001
            return
        s = self._stream("status/scheduler/status")
        self._note("system", "docking finished: %s" % ("docked and resting" if s.get("isLocked") == 1
                                                         else "not on the dock (it may need another go)"))

    async def _cancel_dock(self) -> str:
        if self._dock_task and not self._dock_task.done():
            self._dock_task.cancel()
        self._dock_task = None
        try:
            await self.link.games._mission(1, 0, timeout_ms=2000)   # back to camera Manual
        except Exception:  # noqa: BLE001
            pass
        return "Stopped going home."

    async def _param(self, pid: int) -> float | None:
        """A mode-1 parameter (1 = top speed m/s, 2 = max yaw rate rad/s), or None if Beni doesn't say."""
        from beni import codec
        try:
            data = codec.encode_request("parameter/query", {"modeType": 1, "paramId": pid}, None)
            _, plain, _ = await self.link.request("parameter/query", data, 3000)
            v = codec.decode_reply("parameter/query", plain).get("paramValue")
            return float(v) if v is not None and float(v) > 0 else None
        except Exception:  # noqa: BLE001
            return None

    async def _dance_music(self, seconds: float):
        """The 80s dance track written for this routine's length, once (it ends with a 4 s ending that
        rings over the finale). Rendered before the dance starts, so the first beat lands on time."""
        sid = _sfx.DANCE_TRACKS.get(int(round(seconds)), "dance_beat")
        await _sfx.play(self.link.audio, sid)

    async def _dance(self, style: str, seconds: float, finale: str = "none", moves: list | None = None) -> str:
        """Dance on every axis Beni has (beni/dance.py): wheels, body yaw, head, body pitch and roll, height,
        plus the eyes and the music, 25 times a second."""
        await self._pause_ego()
        d = self.link.drive
        if d.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        self._yield_ego(d)
        if d.state == "armed" and d.owner not in (None, OWNER):
            raise RuntimeError("someone else is driving Beni right now")
        if not self._avoid()["requested"]:
            raise RuntimeError("Beni does not report collision avoidance on, so I won't dance")
        routine = choreo.plan(style, seconds, moves)
        total = choreo.duration(routine)
        await self._stand()
        h_start = d.heading
        vmax = await self._param(1) or 3.0            # unknown: assume fast, so the shuffles stay small
        yaw = await self._param(2)
        yawmax = math.degrees(yaw) if yaw else 90.0
        prev_gear, prev_cap = d.gear, d.cap
        d.set_gear(self.settings["gear"])
        d.cap = 1.0                                   # the choreography sets its own speeds
        eyes = getattr(self.link, "eyes", None)
        from beni import eyes as E
        looks = {"party": E.p_dance(), "rainbow": E.p_rainbow(0.6), "scanner": E.p_scanner(E.rgbw(0, 200, 255), 1.0),
                 "computer": E.p_computer()}
        try:                                          # render it now (cached after the first time)
            await _sfx.packets(_sfx.DANCE_TRACKS.get(int(round(total)), "dance_beat"))
        except Exception:  # noqa: BLE001 - no music is better than no dance
            pass
        music = self._spawn(self._dance_music(total))
        await asyncio.sleep(0.35)                     # the clip's lead-in silence: start on the first beat
        done, blocked, look = [], False, None

        last = [choreo.Pose()]

        def put(pose):
            nonlocal blocked, look
            last[0] = pose
            ax = choreo.axes(pose, vmax, yawmax)
            if ax["forward"] > 0 and self._avoid()["braking"]:      # Beni braking for something ahead
                ax["forward"], blocked = 0.0, True
            d.set_height(meters=pose.height)
            d.update(owner=OWNER, **ax)
            if eyes is not None and pose.eyes != look:
                look = pose.eyes
                eyes.overlay = ("dance", looks.get(look, looks["party"]))

        async def perform(at, seconds):
            t0 = time.monotonic()
            while not self._abort:
                t = time.monotonic() - t0
                if t >= seconds:
                    return
                p = at(t)
                put(p)
                await asyncio.sleep(0.04)

        def routine_at(t):
            p, name = choreo.pose_at(routine, t)
            if name is not None and len(done) <= int(t // (choreo.MOVE_BEATS * choreo.BEAT)):
                done.append(name)
            return p

        finished = False
        try:
            await perform(routine_at, total)
            if not self._abort and finale == "bow":
                await perform(lambda t: choreo.bow_at(t) or choreo.Pose(), 4 * choreo.BEAT)
            if not self._abort and finale == "spin":
                await perform(lambda t: choreo.Pose(turn=yawmax * choreo._smooth(t / 0.4) * choreo._smooth((2.4 - t) / 0.4),
                                                    roll=8, head=-20, height=0.138, eyes="rainbow"), 2.4)
            await perform(lambda t: choreo.Pose(), 0.8)   # settle: level, normal height, head straight
            if h_start is not None and d.heading is not None and not self._abort:
                off = (h_start - d.heading + 180.0) % 360.0 - 180.0
                if abs(off) > 8:                      # face the way it started (the audience)
                    await self._turn_by(off, speed=0.5, max_s=4.0)
            d.update(owner=OWNER)                     # centred: stop, keep standing
            if finale == "jump" and not self._abort:
                await asyncio.sleep(0.4)
                await self._stunt("jump")
            finished = not self._abort
        except Exception as e:  # noqa: BLE001 - e-stop / takeover
            raise RuntimeError("the dance was interrupted: %s" % e) from e
        finally:
            if not finished and d.state == "armed" and d.owner in (None, OWNER):
                # stopped mid-move: ease roll and height back over 0.4 s (Beni doesn't rate-limit them, and a
                # one-frame snap from a lean or a crouch makes it hop); stick and pitch are centred at once
                ax = choreo.axes(last[0], vmax, yawmax)
                h0 = last[0].height
                for k in range(1, 11):
                    f = 1.0 - k / 10.0
                    try:
                        d.update(owner=OWNER, roll=ax["roll"] * f)
                        if h0:
                            d.set_height(meters=h0 + (0.111 - h0) * (k / 10.0))
                    except Exception:  # noqa: BLE001 - taken over / e-stopped meanwhile
                        break
                    await asyncio.sleep(0.04)
            d.gear, d.cap = prev_gear, prev_cap
            d.set_height()                            # back to the normal stand height
            if eyes is not None:
                eyes.overlay = None
            if not finished and music is not None and not music.done():   # stopped, e-stopped, taken over
                music.cancel()
                audio = getattr(self.link, "audio", None)
                if audio is not None and hasattr(audio, "cancel_clip"):
                    audio.cancel_clip()
        moves_txt = choreo.describe([m for m in done if m])
        return "You danced %.0f s (%s%s)%s%s." % (
            total, moves_txt, ", finale: " + finale if finale != "none" else "",
            "; skipped forward shuffles: something close ahead" if blocked else "",
            " until told to stop" if self._abort else "")

    async def _stand(self):
        """Arm (stand up) as the brain if needed, then let the stand-up sway settle."""
        d = self.link.drive
        if d.state == "paused":                       # an e-stop is the person's: never release it from here
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        if d.state == "armed":
            return
        d.engage()
        d.arm(cap=self.settings["speed"], owner=OWNER)
        for _ in range(40):                           # up to ~8 s to stand (robotState 3)
            d.update(owner=OWNER)
            if d.robot_state == 3:
                break
            await asyncio.sleep(0.2)
        else:
            raise RuntimeError("could not stand up")
        # robotState 3 arrives while Beni is still swaying (pitch ~20 deg): a move started then first rolls
        # BACKWARDS (seen live 2026-11-17). Wait >= 0.6 s and until pitch stays within 6 deg for 0.6 s.
        t0, calm = time.monotonic(), 0
        while time.monotonic() - t0 < SETTLE_MAX_S:
            d.update(owner=OWNER)
            p = self._robot().get("pitchAngle")
            calm = calm + 1 if p is None or abs(p) <= 60 else 0
            if calm >= 3 and time.monotonic() - t0 >= 0.6:
                break
            await asyncio.sleep(0.2)

    async def _stunt(self, action: str) -> str:
        """A jump or flip, as the app sends it (drive.stunt: the field pulsed for 10 ticks)."""
        d = self.link.drive
        if d.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        self._yield_ego(d)
        if d.state == "armed" and d.owner not in (None, OWNER):
            raise RuntimeError("someone else is driving Beni right now")
        await self._stand()
        p0 = self._robot().get("pitchAngle") or 0
        d.stunt(action, owner=OWNER)
        pswing, rmax, vmax, states = 0, 0, 0, []
        t_end = time.monotonic() + 3.0                # the trick and the landing
        while time.monotonic() < t_end and not self._abort:
            r = self._robot()
            pswing = max(pswing, abs((r.get("pitchAngle") or 0) - p0))
            rmax = max(rmax, abs(r.get("rollAngle") or 0))
            vmax = max(vmax, abs(r.get("velocity") or 0))
            if not states or states[-1] != r.get("robotState"):
                states.append(r.get("robotState"))
            d.update(owner=OWNER)                     # keep the dead-man fed, sticks centred
            await asyncio.sleep(0.04)
        # Live 2026-11-17: a jump spun the wheels up to 406 cm/s (airborne) with an 18 deg pitch swing; a side
        # flip rolled through +-139 deg. `height` is the leg-height setting and does not change.
        did = vmax > 100 or rmax > 600 or pswing > 150
        out = ["Sent %s." % action.replace("_", " ")]
        out.append("Beni measured: wheels up to %d cm/s, pitch swing %d deg, roll up to %d deg." % (
            vmax, pswing // 10, rmax // 10))
        out.append("Beni did it." if did else
                   "Beni may not have done it (it refuses tricks when the battery is low or it is not balanced, "
                   "usually with a red flash): ask the person if you're not sure.")
        return " ".join(out)

    async def _places(self, action: str, name, anyway: bool = False) -> str:
        odo = getattr(self.link, "odometry", None)
        if odo is None:
            raise RuntimeError("position tracking isn't available here")
        name = (str(name).strip().lower() if name else "")
        known = ", ".join(sorted(odo.places)) or "none"
        if action in ("remember", "go", "here_is", "forget") and not name:
            raise RuntimeError("that needs a place name")
        if action in ("go", "here_is", "forget") and name not in odo.places:
            raise RuntimeError("I don't know a place called %r (known: %s)" % (name, known))
        if action == "remember":
            if odo.heading is None:
                raise RuntimeError("Beni isn't reporting its heading yet")
            odo.remember(name)
            return "Remembered this spot as '%s'. %s" % (name, odo.summary())
        if action == "forget":
            odo.forget(name)
            return "Forgot '%s'." % name
        if action == "here_is":
            off = odo.here_is(name)
            return "OK: you're at '%s' (the estimate moved %.2f m). %s" % (name, off, odo.summary())
        if action == "reset":
            odo.reset()
            return "Started a new map here: this is 'start'."
        if action == "clear_seen":
            return "Removed %d things you'd seen from the map." % odo.clear_seen()
        if action == "go":
            return await self._go_to(name, anyway=anyway)
        if action == "map_walls":
            return await self._map_walls()
        if action == "explore":
            return await self._explore(anyway=anyway)
        if action == "clear_obstacles":
            return "Forgot %d obstacle cells on the map." % odo.clear_obstacles()
        return "Position: " + odo.summary()

    async def _pose_catch_up(self):
        """Beni's own position reaches the map about a second late (beni/bbpose.py): after a leg, wait for it
        before aiming the next one."""
        tr = getattr(getattr(self.link, "odometry", None), "tracker", None)
        if tr is not None and tr.status().get("source"):
            await asyncio.sleep(POSE_LAG_S)

    async def _go_to(self, name: str, anyway: bool = False) -> str:
        """Go to a place: a remembered spot (end facing the way Beni faced there), or a thing Beni saw (scan:
        stop SEEN_STOP_M short of it and face it)."""
        odo = self.link.odometry
        seen = odo.places.get(name, {}).get("kind") == "seen"
        p = odo.places[name]
        return await self._drive_to(lambda: odo.target(name), (p["x"], p["y"]), "'%s'" % name,
                                    SEEN_STOP_M if seen else 0.0, seen, anyway=anyway)

    async def _go_to_point(self, x: float, y: float, anyway: bool = False) -> str:
        """Go to a point on the map (the person tapped it)."""
        odo = self.link.odometry
        return await self._drive_to(lambda: odo.point_target(x, y), (x, y), "the spot you picked", 0.0, False,
                                    anyway=anyway)

    # ------------------------------------------------------------------ navigation (beni/nav.py)
    def _nav(self):
        return getattr(self.link, "nav", None)

    def dark_reason(self) -> str | None:
        """Why Beni can't see obstacles right now (None: it can, or avoidance is off altogether). The firmware
        turns its avoidance off when it is too dark (under 10 lux, back at 15: re_work/media/fw/OBSTACLE.md)."""
        av = self._avoid()
        if av["on"] or not av["requested"]:
            return None
        lux = av.get("lux")
        if lux is not None and lux < 15:
            return "it's too dark for Beni to see obstacles (%s lux; its avoidance needs 15)" % lux
        return "Beni's obstacle avoidance isn't working right now (requested but not on)"

    def check_dark(self, anyway: bool = False):
        why = self.dark_reason()
        if why and not anyway:
            raise RuntimeError("Not driving: %s. Turn a light on, or drive anyway (slowly: it may bump)." % why)

    def nav_status(self) -> dict:
        ns = self._nav()
        r = ns.reading() if ns is not None else None
        return {**self.nav_state, "dark": self.dark_reason(), "ahead_m": r["dist"] if r else None,
                "look": bool(self.settings.get("nav_look", True)), "sense": ns.status() if ns is not None else None}

    def _nav_set(self, **kw):
        self.nav_state.update(kw, ts=int(time.time() * 1000))

    def _reading_here(self, r: dict | None) -> dict | None:
        """A distance reading if it was taken facing the way Beni faces now (it reaches us ~1 s late)."""
        odo = getattr(self.link, "odometry", None)
        if r is None or odo is None or odo.heading is None or not hasattr(odo, "pose_at"):
            return None
        p = odo.pose_at(r["t_mono"])
        return r if p is not None and abs(nav.wrap(p[2] - odo.heading)) < 6 else None

    async def _fresh_reading(self, after: float, wait: float = 2.5) -> dict | None:
        """The distance ahead from readings taken after `after` (time.monotonic), facing the way Beni faces now:
        the nearest of those in the first ~0.4 s (one can be a gap while the map catches up). None: no reading
        came (no black-box log here). dist None: nothing within the camera's range ahead."""
        ns = self._nav()
        if ns is None:
            return None
        t_end, first = time.monotonic() + wait, None
        while not self._abort:
            got = [r for r in ns.recent if r["t_mono"] >= after]
            if got and first is None:
                first = time.monotonic()
            if got and time.monotonic() - first >= 0.4 or (got and time.monotonic() >= t_end):
                d = [r["dist"] for r in got if r["dist"] is not None]
                return {**got[-1], "dist": min(d) if d else None}
            if time.monotonic() >= t_end:
                return None
            await asyncio.sleep(0.1)
        return None

    def _mark_block(self, bumped: bool) -> None:
        """Put what stopped Beni on the map: where its distance reading says, else just ahead of it."""
        odo, ns = self.link.odometry, self._nav()
        r = self._reading_here(ns.reading(2.0)) if ns is not None else None
        ahead = nav.FRONT_M + r["dist"] if r and r["dist"] is not None and r["dist"] < 0.6 else nav.AHEAD_M
        odo.add_obstacles(nav.mark_points(odo.x, odo.y, odo.heading or 0.0, ahead), "bump" if bumped else "brake")

    async def _drive_to(self, target, goal: tuple, label: str, stop_short: float, face_it: bool,
                        anyway: bool = False) -> str:
        """Drive to `goal` (map x, y) along a route round the obstacles on the map (beni/nav.py), in legs: face the
        next waypoint, read the free distance ahead, drive no further than it allows (and at most NAV_LEG_M),
        re-plan. Blocked on the way (Beni braked or bumped, or something close ahead): put it on the map, back off
        and find a way past (_get_past), at most NAV_MAX_BLOCKS times. Ends `stop_short` before the goal, then
        faces it (seen things) or the way Beni faced when the place was saved."""
        self.check_dark(anyway)
        odo = self.link.odometry
        await self._pause_ego()
        await self._stand()
        t = target()
        start, notes, blocks, legs = t["distance"], [], 0, 0
        self._nav_anyway = anyway
        self.nav_state = {"active": True, "kind": "go", "label": label, "goal": [round(goal[0], 3), round(goal[1], 3)],
                          "route": [], "phase": "planning", "text": "Planning a route to %s" % label, "blocks": 0,
                          "started": int(time.time() * 1000), "result": None}
        try:
            while legs < NAV_MAX_LEGS and not self._abort:
                t = target()
                if t["distance"] - stop_short < GO_TOL_M:
                    break
                here = (odo.x, odo.y)
                route = await asyncio.to_thread(nav.plan, here, goal, odo.obstacle_points())   # ~0.1-0.3 s
                if route is None:
                    notes.append("I can't find a way round the obstacles on my map")
                    break
                self._nav_set(route=[[round(x, 2), round(y, 2)] for x, y in route], phase="driving",
                              text="Driving to %s (%.1f m to go)" % (label, nav.route_length(here, route)))
                wp, final = route[0], len(route) == 1
                tw = odo.point_target(*wp)
                leg = min(NAV_LEG_M, tw["distance"] - (stop_short if final else 0.0))
                if leg < 0.05:
                    if final:
                        break
                    legs += 1
                    continue
                if abs(tw["bearing"]) > 6:
                    await self._turn_by(tw["bearing"])
                r = await self._fresh_reading(time.monotonic())
                if r is not None and r["dist"] is not None:
                    if r["dist"] < nav.BLOCKED_M:      # something right there: don't even start this leg
                        self._last_move_bumped, self._last_move_blocked = None, "close ahead (%.2f m)" % r["dist"]
                        why = self._last_move_blocked
                    else:
                        leg = min(leg, r["dist"] - nav.STOP_M)
                        why = None
                elif r is None:                       # no readings at all: shorter legs
                    leg, why = min(leg, nav.UNKNOWN_LEG_M), None
                else:
                    why = None
                if why is None:
                    try:
                        await self._move({"forward": NAV_FORWARD, "distance_m": max(0.05, leg), "anyway": anyway})
                    except RuntimeError as e:
                        notes.append(str(e))
                        break
                    legs += 1
                    why = self._last_move_bumped or self._last_move_blocked
                    await self._pose_catch_up()
                if why:
                    blocks += 1
                    self._nav_set(blocks=blocks, text="Blocked (%s): finding a way round" % why)
                    if blocks > NAV_MAX_BLOCKS:
                        notes.append("blocked %d times on the way (last: %s), so I stopped" % (blocks, why))
                        break
                    give_up = await self._get_past(why, goal, label, bumped=bool(self._last_move_bumped))
                    if give_up:
                        notes.append(give_up)
                        break
            if not self._abort and not notes:
                t = target()                          # where Beni is now, after the last leg
                if face_it and abs(t["bearing"]) > 8:
                    await self._turn_by(t["bearing"])
                    t = target()
                elif t["distance"] < 0.5 and t.get("face") is not None and abs(t["face"]) > 8:
                    await self._turn_by(t["face"])
                    t = target()
        finally:
            self._nav_anyway = False
            try:
                t = target()
            except KeyError:                           # the place was forgotten meanwhile
                pass
            out = "You went %.1f m towards %s and are now %.2f m from it%s%s. %s" % (
                max(0.0, start - t["distance"]), label, t["distance"],
                " (stopped: %s)" % notes[0] if notes else "",
                " (got round %d obstacle%s on the way)" % (blocks, "" if blocks == 1 else "s") if blocks and not notes else "",
                self._targets_text())
            self.nav_state.update(active=False, phase="done", text=out.split(". Beni's tracker")[0], result=out,
                                  ended=int(time.time() * 1000), ts=int(time.time() * 1000))
        return out

    async def _get_past(self, why: str, goal: tuple, label: str, bumped: bool) -> str | None:
        """Blocked on the way: mark it, back off a little, and pick a way past: Claude looks round with the head
        camera and chooses (settings nav_look), or else the planner goes round the new marks. Returns a reason
        to give up, or None to carry on (the caller re-plans)."""
        self._mark_block(bumped)
        if not bumped:                                 # a bump has backed off already
            try:
                await self._move({"forward": -0.4, "distance_m": 0.12})
            except RuntimeError:
                pass
            await self._pose_catch_up()
        if not (self.settings.get("nav_look", True) and self.client is not None):
            return None
        self._nav_set(phase="looking", text="Something's in the way: looking for a way round")
        way = await self._ask_way(goal, label, why)
        if way is None:
            return None
        if way["way"] == "stop":
            return "I looked and couldn't see a way past (%s)" % (way.get("why") or "blocked")
        if way["way"] == "back":
            await self._move({"forward": -0.45, "distance_m": 0.3})
            await self._pose_catch_up()
            return None
        deg = max(15.0, min(135.0, float(way.get("turn_deg") or 45)))
        await self._turn_by(-deg if way["way"] == "left" else deg)
        r = await self._fresh_reading(time.monotonic())
        go = max(0.15, min(1.2, float(way.get("distance_m") or 0.5)))
        if r is not None and r["dist"] is not None:
            if r["dist"] < nav.BLOCKED_M:
                self._mark_block(False)
                return None
            go = min(go, r["dist"] - nav.STOP_M)
        self._nav_set(phase="driving", text="Going %s round it" % way["way"])
        await self._move({"forward": NAV_FORWARD, "distance_m": max(0.05, go), "anyway": self._nav_anyway})
        if self._last_move_bumped or self._last_move_blocked:
            await self._pose_catch_up()
            self._mark_block(bool(self._last_move_bumped))
        else:
            await self._pose_catch_up()
        return None

    async def _ask_way(self, goal: tuple, label: str, why: str) -> dict | None:
        """The brain decides how to get past: look left, right and ahead with the head, then Claude (with the
        brain's own system prompt, personality and effort) picks a way with WAYS. Its line goes to the chat with
        the pictures, and is said out loud."""
        try:
            blocks = await self._look_around()
        except RuntimeError:
            return None
        t = self.link.odometry.point_target(*goal)
        b = t["bearing"]
        where = "straight ahead" if abs(b) < 15 else "behind you" if abs(b) > 165 else "%d deg to your %s" % (
            abs(b), "right" if b > 0 else "left")
        text = ("[You are driving yourself to %s on your map: %.1f m away, %s. You stopped because %s. Above: your "
                "head camera turned left, right and straight ahead; your body did not move. Choose how to get past: "
                "turn left or right by turn_deg and drive distance_m (then you head for the target again); back = "
                "reverse a little and try again; stop = there is no way through (a wall or closed door all across, "
                "or a drop). Pick the side nearer the target when both look clear, and leave room for your width.]"
                % (label, t["distance"], where, why))
        try:
            resp = await self._abortable(self.client.messages.create(
                model=MODEL, max_tokens=MAX_TOKENS.get(self.settings["effort"], 4000),
                timeout=TIMEOUT_S.get(self.settings["effort"], 60.0),
                system=[{"type": "text", "text": self._system(), "cache_control": {"type": "ephemeral"}}],
                tools=[WAYS], tool_choice={"type": "tool", "name": "choose_way"},
                output_config={"effort": self.settings["effort"]},
                messages=[{"role": "user", "content": blocks + [{"type": "text", "text": text}]}]))
        except Exception as e:  # noqa: BLE001 - no answer: the planner goes round the marks instead
            self._note("system", "Couldn't ask the brain which way to go (%s): going round by the map" % type(e).__name__)
            return None
        if resp is None:
            return None
        way = next((dict(blk.input or {}) for blk in resp.content if getattr(blk, "type", "") == "tool_use"), None)
        if not way or way.get("way") not in ("left", "right", "back", "stop"):
            return None
        tid = int(time.time() * 1000)
        images = [u for u in (self._keep_shot(c, tid, i) for i, c in enumerate(x for x in blocks if x.get("type") == "image")) if u]
        say = str(way.get("say") or "").strip()
        decided = {"left": "go left round it", "right": "go right round it", "back": "back up and try again",
                   "stop": "stop: no way through"}[way["way"]]
        self._note("beni", plain(say) if say else "I'll %s." % decided,
                   actions=[{"tool": "look_around", "input": {}, "error": False, "images": images,
                             "result": "On the way to %s, blocked (%s). Decided to %s%s%s." % (
                                 label, why, decided,
                                 " (%d deg, %.1f m)" % (float(way.get("turn_deg") or 45), float(way.get("distance_m") or 0.5))
                                 if way["way"] in ("left", "right") else "",
                                 ": %s" % way["why"] if way.get("why") else "")}],
                   **({"sounds": sounds_in(say)} if say and SFX_TAG.search(say) else {}))
        if say and self.link.state == "ready" and not self._abort:
            self._spawn(self._speak(say))             # while it drives on
        return way

    async def _map_walls(self) -> str:
        """Turn round on the spot in 8 steps of 45 deg, holding still at each, so Beni's depth camera's outline of
        what is in front of it (beni/nav.py) lands on the map: the walls and furniture all round."""
        ns = self._nav()
        if ns is None:
            raise RuntimeError("Beni's obstacle outline isn't available here")
        d = self.link.drive
        if d.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        await self._pause_ego()
        await self._stand()
        o0, c0 = ns.counts["outlines"], ns.counts["cells"]
        self.nav_state = {"active": True, "kind": "walls", "label": "the walls", "route": [], "phase": "mapping",
                          "text": "Turning round to map the walls", "started": int(time.time() * 1000), "result": None}
        try:
            for k in range(8):
                if self._abort:
                    break
                self._nav_set(text="Mapping the walls: %d of 8" % (k + 1))
                await asyncio.sleep(nav.WALL_HOLD_S)       # still: the outline reaches us ~1 s late
                await self._turn_by(45)
            if not self._abort:
                await asyncio.sleep(nav.WALL_HOLD_S)
        finally:
            got, cells = ns.counts["outlines"] - o0, ns.counts["cells"] - c0
            out = ("Turned all the way round: %d new obstacle cells from %d outlines (%d on the map now)."
                   % (cells, got, len(self.link.odometry.obstacles)) if got else
                   "Turned round, but Beni's depth camera sent no outline (is its black-box log reachable?).")
            if self._abort:
                out = "Stopped mapping the walls. " + out
            self.nav_state.update(active=False, phase="done", text=out, result=out, ended=int(time.time() * 1000),
                                  ts=int(time.time() * 1000))
        return out

    async def _scan_around(self, steps: int = 8) -> None:
        """Turn right round on the spot, holding still at each step so the depth camera's outline reaches the map,
        marking the walls (obstacles) and the open space (free) all round. Like _map_walls' turn, but the caller
        owns the nav_state (so it works as one step of a bigger job like _explore)."""
        for _ in range(steps):
            if self._abort:
                return
            await asyncio.sleep(nav.WALL_HOLD_S)           # still: the outline reaches us ~1 s late
            await self._turn_by(360.0 / steps)
        if not self._abort:
            await asyncio.sleep(nav.WALL_HOLD_S)

    async def _explore(self, max_areas: int = EXPLORE_MAX_AREAS, anyway: bool = False) -> str:
        """Map the area on its own. Scan all round, then drive to the nearest unmapped frontier — the boundary
        between the space Beni has seen free and the never-seen beyond (beni/nav.frontiers) — map there, and
        repeat until nothing new is reachable or `max_areas` trips are made. Each trip uses the same safe driver
        as 'go' (route round obstacles, stop for what's close, get past blocks). Returns a summary."""
        self.check_dark(anyway)
        ns = self._nav()
        if ns is None:
            raise RuntimeError("Beni's obstacle outline isn't available here")
        if self.link.drive.state == "paused":
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        odo = self.link.odometry
        await self._pause_ego()
        await self._stand()
        self._nav_anyway = anyway
        visited: list[tuple[float, float]] = []
        areas, scanned_empty = 0, False
        self.nav_state = {"active": True, "kind": "explore", "label": "the area", "route": [], "phase": "scanning",
                          "text": "Looking around to start the map", "areas": 0, "goal": None,
                          "started": int(time.time() * 1000), "result": None}
        try:
            await self._scan_around()                      # seed free space + obstacles all round
            while areas < max_areas and not self._abort:
                here = (odo.x, odo.y)
                fro = nav.frontiers(odo.free_cells(), set(odo.obstacles), here=here)
                fro = [f for f in fro if all(math.hypot(f["x"] - v[0], f["y"] - v[1]) > nav.FRONTIER_REACH_M
                                             for v in visited)]
                if not fro:
                    if scanned_empty:
                        break                              # scanned and still nothing new within reach: done
                    self._nav_set(phase="scanning", text="Looking around for anywhere new")
                    await self._scan_around()
                    scanned_empty = True
                    continue
                scanned_empty = False
                goal = None                                # the nearest frontier there is a route to
                for f in sorted(fro, key=lambda f: f["dist"]):
                    if await asyncio.to_thread(nav.plan, here, (f["x"], f["y"]), odo.obstacle_points()) is not None:
                        goal = f
                        break
                if goal is None:
                    break                                  # frontiers exist but none reachable
                areas += 1
                visited.append((goal["x"], goal["y"]))
                self._nav_set(phase="driving", areas=areas, goal=[goal["x"], goal["y"]],
                              text="Exploring: heading to a new area (%d, %.1f m off)" % (areas, goal["dist"]))
                await self._drive_to(lambda: odo.point_target(goal["x"], goal["y"]), (goal["x"], goal["y"]),
                                     "a new area", EXPLORE_STOP_M, False, anyway=anyway)
                if self._abort:
                    break
                self._nav_set(phase="scanning", text="Mapping this new area")
                await self._scan_around()                  # map here before choosing the next frontier
        finally:
            self._nav_anyway = False
            cells = len(odo.obstacles)
            tail = ("Stopped." if self._abort else
                    "Looks like I've mapped everywhere I can reach." if areas < max_areas else
                    "Reached the trip limit — run it again to go further.")
            out = "Explored %d new area%s; the map has %d obstacle cells now. %s" % (
                areas, "" if areas == 1 else "s", cells, tail)
            self.nav_state.update(active=False, phase="done", text=out, result=out,
                                  ended=int(time.time() * 1000), ts=int(time.time() * 1000))
        return out

    async def _turn_by(self, deg: float, speed: float = 0.75, max_s: float | None = None) -> tuple[float, float]:
        """Turn on the spot by `deg` (+ right) on the body heading (drive.heading, beni/drive.py).

        Measured live (2026-11-18): Beni's yaw rate is ~90 deg/s x (|turn| - 0.27): nothing below ~0.25, 2 deg/s
        at 0.3, 30 deg/s at 0.6; it stops at once when the stick centres (and settles back ~2 deg). The drive
        lifts every turn past that dead zone (drive.turn_stick), so it cruises at `speed` (stick ~0.82, ~50
        deg/s), finishes at TURN_FINISH (stick 0.45, ~16 deg/s) for the last 25 deg, and stops
        when the heading is within 2 deg, allowing only for the ~0.1 s report lag. The drive's speed cap is
        lifted meanwhile (a capped turn falls into the dead zone). Flips the command once if the body turns the
        wrong way. Returns (turned deg, seconds)."""
        d = self.link.drive
        h0 = d.heading
        if h0 is None:
            raise RuntimeError("Beni isn't reporting its heading yet")
        max_s = max_s or min(30.0, 4.0 + abs(deg) / 25.0)
        prev_cap, d.cap = d.cap, 1.0
        sign, flipped = 1.0, False
        t0 = time.monotonic()
        last_t, last_h, rate = t0, h0, 0.0
        try:
            while time.monotonic() - t0 < max_s and not self._abort:
                now, h = time.monotonic(), d.heading
                if h is None:
                    break
                if now - last_t >= 0.1:
                    rate, last_t, last_h = (h - last_h) / (now - last_t), now, h
                done = h - h0
                err = deg + math.copysign(TURN_SETTLE_DEG, deg) - done     # aim past it: it settles back
                if not flipped and done * deg < 0 and abs(done) > 15:    # going the wrong way round
                    sign, flipped = -sign, True
                if abs(err) <= 2 or abs(err) <= abs(rate) * 0.1:
                    break
                cmd = speed if abs(err) > 25 else TURN_FINISH
                d.update(owner=OWNER, turn=sign * math.copysign(cmd, err))
                await asyncio.sleep(0.04)
            t_end = time.monotonic() + 0.6             # stop and settle
            while time.monotonic() < t_end:
                d.update(owner=OWNER)
                await asyncio.sleep(0.04)
        finally:
            d.cap = prev_cap
        return (d.heading - h0) if d.heading is not None else 0.0, time.monotonic() - t0

    async def _quiet(self, on: bool):
        """Mute/unmute Beni's speaker (to hush the HMS error beep during a nudge); best-effort."""
        s = getattr(self.link, "settings", None)
        if s is not None:
            try:
                await s.mute("nudge", on)
            except Exception:  # noqa: BLE001
                pass

    async def _move(self, args: dict) -> str:
        d = self.link.drive
        if d.state == "paused":                       # an e-stop is the person's: never release it from here
            raise RuntimeError("Beni is e-stopped; the person has to release it first")
        self._yield_ego(d)
        if d.state == "armed" and d.owner not in (None, OWNER):
            raise RuntimeError("someone else is driving Beni right now")
        axes = {k: max(-1.0, min(1.0, float(args.get(k, 0.0) or 0.0))) for k in ("forward", "turn", "pan", "pitch")}
        if args.get("height_cm") is not None:         # crouch / stretch: kept until changed or Beni sits
            d.set_height(meters=max(8.0, min(15.0, float(args["height_cm"]))) / 100)
        target = args.get("distance_m")
        target = max(0.05, min(MAX_DIST_M, float(target))) if target else None
        if target and abs(axes["forward"]) < 0.05:
            axes["forward"] = 0.6                     # a distance with no speed: a sensible default
        secs = max(0.2, min(MAX_MOVE_S, float(args.get("seconds") or (MAX_MOVE_S if target else 2.0))))
        nudge = bool(args.get("nudge"))
        if nudge:                                     # a push: gentle, forward only (avoidance goes off below)
            axes["forward"] = min(NUDGE_FWD, abs(axes["forward"]) or NUDGE_FWD)
            axes["turn"] = 0.0
        drives = abs(axes["forward"]) > 0.01 or abs(axes["turn"]) > 0.01 or bool(args.get("turn_deg"))
        av = self._avoid()
        if drives and not nudge and not av["requested"]:
            raise RuntimeError("Beni does not report collision avoidance on (obstacleAvoidanceFlags=%s), so "
                               "I won't drive" % av["flags"])
        if (axes["forward"] > 0.01 or (target and axes["forward"] >= 0)) and not nudge:
            self.check_dark(bool(args.get("anyway")) or self._nav_anyway)   # no blind drives (beni/nav.py)
        await self._stand()
        d.cap = self.settings["speed"]                # settings may have changed while standing
        prev_gear = d.gear
        d.set_gear("low" if nudge else self.settings["gear"])   # nudge pushes in low gear
        turned_txt = ""
        if args.get("turn_deg"):
            want = max(-720.0, min(720.0, float(args["turn_deg"])))
            try:
                turned, took = await self._turn_by(want)
            except Exception as e:  # noqa: BLE001
                d.gear = prev_gear
                raise RuntimeError("the turn was interrupted: %s" % e) from e
            turned_txt = "You turned %.0f deg %s (asked %.0f) in %.1f s. " % (
                abs(turned), "right" if turned >= 0 else "left", want, took)
            axes["turn"] = 0.0
            if not (target or abs(axes["forward"]) > 0.01 or abs(axes["pan"]) > 0.01 or abs(axes["pitch"]) > 0.01):
                d.gear = prev_gear
                return turned_txt.strip() + " " + self._targets_text()
        blind = not self._avoid()["on"]               # avoidance requested but not effective (too dark...)
        if blind and abs(axes["forward"]) > BLIND_FORWARD:   # nothing will brake for us: go gently
            axes["forward"] = math.copysign(BLIND_FORWARD, axes["forward"])
        t_move0 = d.clock() if hasattr(d, "clock") else time.monotonic()
        self._last_move_bumped = self._last_move_blocked = None
        # Beni's own distance ahead (beni/nav.py): ~1 s late, so the free distance now is the reading minus
        # what Beni has driven since it was taken. Only readings taken facing this way count.
        ns = self._nav()
        guard = ns is not None and axes["forward"] > 0.01 and abs(axes["turn"]) < 0.01 and not nudge
        r0 = self._reading_here(ns.reading()) if guard else None
        if r0 is not None and r0["dist"] is not None and r0["dist"] < nav.STOP_M + 0.05:
            d.gear = prev_gear
            self._last_move_blocked = "close ahead (%.2f m)" % r0["dist"]
            return ("%sYou didn't drive: your depth camera sees something only %.2f m ahead. Turn or look first. %s"
                    % (turned_txt, r0["dist"], self._targets_text()))
        track: collections.deque = collections.deque(maxlen=200)    # (t, metres) for the distance guard
        # Distance = integral of Beni's SIGNED velocity (cm/s). Not tripOdomDis: that counts balancing sway
        # (+0.35 m in 10 s standing still).
        dist, vmax, blocked = 0.0, 0, None
        asked = dict(axes)                            # the guard / braking zero "forward" on the way
        bumped, t_go = None, time.monotonic()
        progress: collections.deque = collections.deque()   # (t, metres) for the stuck check
        if nudge:
            d.set_avoidance(False)                    # push with avoidance off; restored in `finally`
            await self._quiet(True)                   # mute the error beep while shoving things
        try:
            t_end = time.monotonic() + secs
            t_prev = time.monotonic()
            while time.monotonic() < t_end:           # 25 Hz, inside the gateway's dead-man
                r = self._robot()
                now = time.monotonic()
                dist += (r.get("velocity") or 0) / 100.0 * (now - t_prev)
                t_prev = now
                vmax = max(vmax, abs(r.get("velocity") or 0))
                track.append((now, dist))
                if axes["forward"] > 0 and blocked is None and self._avoid()["braking"]:
                    blocked, axes = True, {**axes, "forward": 0.0}   # Beni braked for something ahead
                    self._last_move_blocked = "Beni braked for something"
                    if not any(axes.values()):
                        break
                if guard and blocked is None:
                    rd = self._reading_here(ns.reading())
                    if rd is not None and rd["dist"] is not None:
                        then = next((m for t_, m in track if t_ >= rd["t_mono"]), 0.0)
                        free = rd["dist"] - (dist - then) - abs(r.get("velocity") or 0) / 100.0 * 0.35
                        if free < nav.STOP_M:
                            blocked, axes = "distance", {**axes, "forward": 0.0}
                            self._last_move_blocked = "close ahead (about %.2f m)" % max(0.0, free + nav.STOP_M - 0.1)
                            if not any(axes.values()):
                                break
                if self._abort:                       # "stop" heard on Beni's mic
                    break
                if abs(axes["forward"]) > 0.01:       # bumped into something, or pushing against it
                    b = d.bump_since(t_move0) if hasattr(d, "bump_since") else None
                    progress.append((now, dist))
                    while progress and now - progress[0][0] > STALL_S:
                        progress.popleft()
                    stuck = (abs(axes["forward"]) >= 0.3 and now - t_go > 1.5 + STALL_S and progress
                             and abs(dist - progress[0][1]) < STALL_M)
                    if b or stuck:
                        bumped = b["source"] if b else "stuck: no progress although driving"
                        break
                # distance_m: stop when the measured distance plus the ~0.3 s roll-on reaches the target
                if target and abs(dist) + abs(r.get("velocity") or 0) / 100.0 * 0.3 >= target:
                    break
                d.update(owner=OWNER, **axes)
                await asyncio.sleep(0.04)
            secs_done = secs - max(0.0, t_end - time.monotonic())
            d.update(owner=OWNER)                     # centred: stop, keep standing
            if bumped:                                # back off ~10 cm, away from whatever it hit
                back = -math.copysign(0.4, axes["forward"])
                t_b = time.monotonic() + 0.35
                while time.monotonic() < t_b:
                    d.update(owner=OWNER, forward=back)
                    await asyncio.sleep(0.04)
                d.update(owner=OWNER)
                self._last_move_bumped = bumped
            t_stop = time.monotonic() + 0.8           # it rolls on briefly: count that too
            while time.monotonic() < t_stop:
                now = time.monotonic()
                dist += (self._robot().get("velocity") or 0) / 100.0 * (now - t_prev)
                t_prev = now
                d.update(owner=OWNER)
                await asyncio.sleep(0.04)
        except Exception as e:  # noqa: BLE001 — e.g. the person e-stopped or took over the drive
            raise RuntimeError("the move was interrupted: %s" % e) from e
        finally:
            d.gear = prev_gear
            if nudge:
                d.set_avoidance(True)                 # avoidance back on after the push
                await self._quiet(False)
        what = ", ".join("%s %.1f" % kv for kv in asked.items() if kv[1]) or "no motion"
        drove = abs(asked["forward"]) > 0.01
        if drove:
            out = ["You drove %.2f m %s in %.1f s (%s%s), top speed %d cm/s." % (
                abs(dist), "forward" if dist >= 0 else "backward", secs_done, what,
                ", target %.2f m" % target if target else "", vmax)]
        elif abs(asked["turn"]) > 0.01:
            out = ["You turned %s on the spot for %.1f s (%s). For an exact angle use turn_deg." % (
                       "right" if asked["turn"] > 0 else "left", secs_done, what)]
        else:
            out = ["You moved your head for %.1f s (%s)." % (secs_done, what)]
        if bumped:
            out.append("You BUMPED into something (%s), stopped and backed off a little. Look before going on." % bumped)
        if blind:
            out.append("Your obstacle avoidance is %s: you drove slowly." % self._avoid()["text"])
        if blocked == "distance":
            out.append("You stopped: your depth camera saw something close ahead (%s). Turn or look first."
                       % self._last_move_blocked)
        elif blocked is not None:
            out.append("You braked for something ahead (your obstacle avoidance stopped you): turn or look first.")
        elif drove and abs(dist) < 0.05 and not bumped:
            out.append("You hardly moved: drive longer or a bit faster if the way is clear, or something is in the way.")
        if nudge:
            out.append("You pushed with your obstacle avoidance off (nudge); it's back on now.")
        out.append("Now standing still; the picture is from after the move.")
        return " ".join(out)

    async def _restart_listening(self):
        try:
            await self.set_listening(False)
            await self.set_listening(True)
        except Exception as e:  # noqa: BLE001 - shown in the chat's error line, not lost in a task
            self.last_error = "listening: %s" % e

    # ---------------------------------------------------------------- wake-word listening on Beni's mic
    def _kws_cfg(self) -> tuple:
        st = self.settings
        return st.get("kws_mode", "both"), float(st.get("kws_threshold", 0.55)), float(st.get("kws_gain", 4.0))

    async def set_listening(self, on: bool, remember: bool = False):
        """remember: the person switched it (saved, so a gateway restart turns it back on). Serialised: the
        spotter takes seconds to load, and two overlapping starts used to run two listen loops (one "Beni
        Beni" -> two turns)."""
        if remember and self.settings.get("listening") != on:
            self.update_settings({"listening": on})
        if self._listen_lock is None:
            self._listen_lock = asyncio.Lock()
        async with self._listen_lock:
            await self._set_listening(on)

    async def _set_listening(self, on: bool):
        if on and not self.listening:
            if self.client is None:
                raise RuntimeError("no Anthropic API key (BENI_ANTHROPIC_KEY_FILE)")
            cfg = self._kws_cfg()
            while self._spotter is None or self._spotter_cfg != cfg:   # settings changed while it loaded: again
                from beni import kws
                try:
                    sp = await asyncio.to_thread(kws.CombinedSpotter, *cfg)
                except kws.Unavailable as e:
                    raise RuntimeError("wake word unavailable: %s" % e) from e
                self._spotter, self._spotter_cfg = sp, cfg
                cfg = self._kws_cfg()
            self.listening = True
            self._listen_task = asyncio.get_running_loop().create_task(self._listen_loop(), name="brain-listen")
        elif not on and self.listening:
            self.listening = False
            if self._listen_task:
                self._listen_task.cancel()
                self._listen_task = None

    def start_wake_test(self, seconds: int = WAKE_TEST_S) -> dict:
        """Record Beni's mic for `seconds` while the person says "Beni Beni" a number of times. Detections
        ping instead of starting a conversation. The recording (s16le 48 kHz) and the detection times are
        saved under data/captures/ so the spotter can be tuned on real speech in the real room."""
        if not self.listening:
            raise RuntimeError("turn listening on first")
        seconds = max(10, min(120, int(seconds)))
        self._wake_test = {"active": True, "t0": time.monotonic(), "seconds": seconds, "pcm": bytearray(),
                           "hits": [], "started": int(time.time() * 1000), "path": None}
        return self.wake_test_status()

    def wake_test_status(self) -> dict:
        wt = self._wake_test
        if wt is None:
            return {"active": False}
        left = max(0.0, wt["seconds"] - (time.monotonic() - wt["t0"])) if wt["active"] else 0.0
        return {"active": wt["active"], "seconds": wt["seconds"], "left": round(left, 1),
                "heard": sum(1 for h in wt["hits"] if h["hit"] == "wake"), "hits": wt["hits"],
                "saved": os.path.basename(wt["path"]) if wt["path"] else None}

    def _wake_test_feed(self, pcm: bytes):
        wt = self._wake_test
        if not wt["active"]:
            return
        wt["pcm"] += pcm
        if time.monotonic() - wt["t0"] >= wt["seconds"]:
            wt["active"] = False
            if self.data_dir:
                base = os.path.join(self.data_dir, "captures", "wake-%s" % time.strftime("%Y%m%d-%H%M%S"))
                wt["path"] = base + ".s16"
                self._spawn(asyncio.to_thread(self._save_wake_test, base, bytes(wt["pcm"]),
                                              {"seconds": wt["seconds"], "rate": 48000, "hits": wt["hits"]}))
            wt["pcm"] = bytearray()
            self._note("system", "wake-word test: heard “Beni Beni” %d times in %d s" % (
                sum(1 for h in wt["hits"] if h["hit"] == "wake"), wt["seconds"]))

    def _save_wake_test(self, base: str, pcm: bytes, meta: dict):
        """A wake-word test recording (in a thread: it can be 10 MB). Only the last WAKE_TESTS_KEEP are kept."""
        try:
            d = os.path.dirname(base)
            os.makedirs(d, exist_ok=True)
            with open(base + ".s16", "wb") as f:
                f.write(pcm)
            with open(base + ".json", "w", encoding="utf-8") as f:
                json.dump(meta, f)
            old = sorted(x for x in os.listdir(d) if x.startswith("wake-") and x.endswith(".s16"))
            for x in old[:-WAKE_TESTS_KEEP]:
                for ext in (".s16", ".json"):
                    try:
                        os.remove(os.path.join(d, x[:-4] + ext))
                    except OSError:
                        pass
        except OSError as e:
            self.last_error = "wake test not saved: %s" % e

    async def _listen_loop(self):
        """Beni's mic -> local wake-word spotter (beni/kws.py: "Beni Beni", "stop"). Nothing goes to Whisper
        until "Beni Beni" is heard (or during the follow-up window after a reply): then the next phrase is
        captured with an energy VAD and transcribed. Replaced 2026-11-17 the earlier design that sent every
        utterance to Whisper and matched the name afterwards (slow, misheard as Betty/Penny, and all speech
        in the room went to the speech server).

        The loop never waits for the brain (it drains the mic in real time, dropping any backlog) and ignores
        audio only while Beni speaks a reply (plus 0.4 s echo); chimes don't mute it, so "Beni Beni, come
        here" said in one breath still works."""
        from beni.audio import EARCONS, pcm_level
        q = await self.link.audio.listen()
        loop = asyncio.get_running_loop()
        pool = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="kws")
        spotter = self._spotter
        floor, buf, voiced, silence, quiet_until = 0.004, bytearray(), 0, 0, 0.0
        cap_wake = cap_busy = False                       # the capture under way: after a wake word? during a turn?
        recent = collections.deque(maxlen=250)          # last 5 s of frame levels (noise-floor estimate)
        n_frames, sm = 0, 0.0                           # sm: level smoothed over ~80 ms (one click != speech)
        pre = collections.deque(maxlen=PREROLL_FRAMES)   # audio just before speech starts (first syllable)
        failed = None
        try:
            while self.listening:
                pcm = await q.get()
                if q.qsize() > 50:                    # > 1 s behind: drop the backlog, never hear the past
                    while q.qsize() > 2:
                        q.get_nowait()
                    buf.clear(); voiced = silence = 0
                    spotter.reset()
                    continue
                if self._wake_test is not None:
                    self._wake_test_feed(pcm)
                playing = self.link.audio.playing
                chime = playing in EARCONS
                if not playing and time.monotonic() < getattr(self.link.audio, "busy_until", 0.0):
                    playing = "robot-sound"               # one of Beni's own sounds playing on the robot
                if playing and not chime:             # Beni speaking / a sound: ignore it all (or it could
                    quiet_until = time.monotonic() + SPEECH_TAIL_S   # wake itself, or answer itself)
                    continue
                # A chime can't sound like "Beni Beni", so the spotter keeps listening through it (muting it
                # there cost Beni's model the end of the wake word, live 2026-11-17: 10 of 23 caught live,
                # 21 of 23 offline). Speech capture still skips chimes: its VAD would count them as speech.
                if not (time.monotonic() < quiet_until and not chime):
                    hit = await loop.run_in_executor(pool, spotter.feed, pcm)
                    if hit:
                        await self._on_hit(hit)
                        if hit == "wake":
                            buf.clear(); pre.clear(); voiced = silence = 0
                        continue
                if chime:
                    quiet_until = time.monotonic() + 0.25
                    continue
                if time.monotonic() < quiet_until:
                    continue
                lvl = pcm_level(pcm)
                sm = 0.7 * sm + 0.3 * lvl
                recent.append(lvl)
                n_frames += 1
                if n_frames % 10 == 0 and len(recent) >= 50:  # floor = the background between sounds: the
                    floor = sorted(recent)[len(recent) * 30 // 100]   # 30th percentile of the last 5 s (a running
                thr = min(SPEECH_MAX_THR, max(SPEECH_MIN, floor * 2.5))  # average crept up with any chatter)
                self._levels = (lvl, floor, thr)
                armed = time.monotonic() < self._armed_until
                if not (armed or buf):                                       # not capturing: spotter only
                    pre.append(pcm)
                    self._hearing = False
                    if self._wake_waiting:                                   # a wake, then nothing at all
                        self._wake_waiting = False
                        self._note("system", "didn’t hear anything after “Beni Beni”")
                    continue
                speaking = sm > thr
                if not buf:
                    if not speaking:
                        pre.append(pcm)
                        continue
                    buf += b"".join(pre)                                     # keep the first syllable
                    pre.clear()
                    cap_wake, cap_busy = self._wake_waiting, self.lock.locked()
                    self._wake_waiting = False
                buf += pcm
                voiced += 1 if speaking else 0
                silence = 0 if speaking else silence + 1
                self._hearing = voiced >= 5
                ended = silence >= END_SILENCE_FRAMES                        # a real pause, not between words
                if ended or len(buf) > 48000 * 2 * 15:
                    utter, n_voiced = bytes(buf), voiced
                    buf.clear(); voiced = silence = 0
                    self._hearing = False
                    self._armed_until = 0.0
                    if n_voiced >= 10:                                       # >= 0.2 s of speech
                        t = loop.create_task(self._utterance(utter, {"floor": round(floor, 4), "thr": round(thr, 4),
                                                                    "ended": "pause" if ended else "max",
                                                                    "wake": cap_wake, "busy": cap_busy}))
                        self._tasks.add(t)
                        t.add_done_callback(self._tasks.discard)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - say so, and let it be started again (link restarts it)
            failed = "%s: %s" % (type(e).__name__, e)
        finally:
            self.link.audio.unlisten(q)
            pool.shutdown(wait=False)
            if failed is not None:
                self.listening = False
                self._listen_task = None
                self.last_error = "listening stopped: %s" % failed[:200]
                self._note("system", "I stopped listening for “Beni Beni” (%s)" % failed[:120])

    async def _on_hit(self, hit: str):
        """The spotter heard "Beni Beni" or "stop"."""
        wt = self._wake_test
        if wt is not None and wt.get("active"):     # calibration: count it, ping, don't start a conversation
            wt["hits"].append({"t": round(time.monotonic() - wt["t0"], 2), "hit": hit,
                               "engine": getattr(self._spotter, "last_engine", None)})
            self._spawn(self._chime("ready"))
            return
        busy = self.lock.locked() or (self._turn_task is not None and not self._turn_task.done())
        if hit == "stop":
            following = getattr(self.link, "follow", None) is not None and bool(self.link.follow.mode)
            docking = self._dock_task is not None and not self._dock_task.done()
            if busy or following or docking:
                self.stop("heard “stop”")             # the same as the Stop button
                self._spawn(self._chime("stopped"))
            return
        if busy:                                      # mid-turn: "stop" counts; "Beni Beni" = listen when done
            self._wake_pending = True
            return
        self.stats["wakes"] += 1
        self._note("wake", "Beni Beni")
        self._armed_until = time.monotonic() + WAKE_WINDOW_S
        self._wake_waiting = True
        self._spawn(self._wake_chime())

    def _is_echo(self, heard: str) -> bool:
        """True if what was heard is mostly the words Beni itself said in the last 20 s."""
        said, t = self._last_said
        if not said or time.monotonic() - t > 20:
            return False
        words = lambda x: [w for w in re.findall(r"[a-z']+", x.lower()) if len(w) > 2]
        h, s = words(heard), set(words(said))
        return len(h) >= 2 and sum(w in s for w in h) / len(h) >= 0.6

    def _keep_utterance(self, pcm48: bytes, info: dict):
        """Keep the last KEEP_UTTERANCES captured phrases (raw mic audio + levels + what Whisper heard) under
        data/captures/ for tuning. Local only; everything it holds was also sent to the STT server."""
        if not self.data_dir:
            return
        try:
            from beni.audio import pcm_level
            d = os.path.join(self.data_dir, "captures")
            os.makedirs(d, exist_ok=True)
            name = "utter-%s.s16" % time.strftime("%Y%m%d-%H%M%S")
            with open(os.path.join(d, name), "wb") as f:
                f.write(pcm48)
            frames = [pcm_level(pcm48[i:i + 1920]) for i in range(0, len(pcm48) - 1919, 1920)]
            with open(os.path.join(d, "utterances.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"file": name, "seconds": round(len(pcm48) / 96000, 2),
                                    "peak": round(max(frames or [0]), 4), **info}) + "\n")
            old = sorted(x for x in os.listdir(d) if x.startswith("utter-"))
            for x in old[:-KEEP_UTTERANCES]:
                os.remove(os.path.join(d, x))
            log = os.path.join(d, "utterances.jsonl")       # its index: as many lines as there are files
            if os.path.getsize(log) > 64 * 1024:
                with open(log, encoding="utf-8") as f:
                    lines = f.readlines()
                with open(log, "w", encoding="utf-8") as f:
                    f.writelines(lines[-KEEP_UTTERANCES:])
        except OSError:
            pass

    async def _wake_chime(self):
        """The "I'm listening" chime, but only if the person paused after "Beni Beni": if they're already
        saying the rest ("Beni Beni, come here"), a chime would just talk over them."""
        await asyncio.sleep(0.45)
        if not self._hearing and time.monotonic() < self._armed_until:
            await self._chime("listen")

    def _spawn(self, coro) -> asyncio.Task:
        t = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    async def _utterance(self, pcm48: bytes, info: dict | None = None):
        """A phrase captured after the wake word (or in the follow-up window): Whisper, then the brain.
        Beni's mic is quiet, so the phrase is brought up to a normal speaking level first (quiet audio is
        where speech recognisers drop words)."""
        self._transcribing += 1
        text = ""
        try:
            loud = await asyncio.to_thread(_sfx.normalize, pcm48, -20.0, -2.0)
            wav = await asyncio.to_thread(voice.pcm_to_wav16k, loud)
            res = await voice.stt(wav, already_wav16k=True, detail=True)
            text, lp = (res["text"], res["logprob"]) if isinstance(res, dict) else (res, None)
        except Exception as e:  # noqa: BLE001
            self.last_error = "stt: %s" % e
            return
        finally:
            self._transcribing -= 1
        info = info or {}
        wake = bool(info.get("wake"))
        why = None
        if info.get("busy") or self.lock.locked():   # captured while Beni was busy: never answer it later
            why = "while I was busy"
        elif lp is not None and lp < (MIN_LOGPROB_WAKE if wake else MIN_LOGPROB_FOLLOWUP):
            why = "unsure it was speech (confidence %.2f)" % lp
        elif not wake and text and all(p.strip(" ,.!?").lower() in PHANTOMS
                                       for p in re.split(r"[.!?]+", text) if p.strip(" ,")):
            why = "not addressed to me"
        if why:                                       # kept for tuning, not a turn
            self.overheard.append({"ts": int(time.time() * 1000), "text": text, "why": why})
            return
        text = strip_wake(text)
        if text and self._is_echo(text):              # Beni hearing its own last reply
            self._note("system", "ignored my own voice")
            return
        if not text or text.lower().strip(" .!?") in HALLUCINATIONS:
            self._note("system", "didn’t catch that")
            return
        self.stats["heard"] += 1
        # kept for tuning only once it is a turn: overheard room talk stays in memory (self.overheard)
        self._keep_utterance(pcm48, dict(info, text=text, logprob=lp))
        await self._chime("gotit")
        await self.ask(text, source="voice")
