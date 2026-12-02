"""Beni's boot fault log (beni/bootlog.py): the start-up avoidance glitch is labelled harmless."""
from beni import bootlog as B

LOG = """2026-11-20 21:56:04.207 | [ACTION] #8373 RPC UPDATE desired_state_snapshot target=/rpc/function/hms_action_state_sync fault=0x00000000 inst=— sev=Info status=TIMED_OUT
2026-11-20 21:56:04.695 | [FAULT] #1 ASSERT code=0xF0080003 perception::obstacle_avoidance_software_data_error(避障软件或数据异常) inst=— sev=Error rev=1
2026-11-20 21:56:04.699 | [ACTION] #5646 MOTION TRIGGER action_id=451 target=/cmd/motion/play_cmd fault=0xF0080003 inst=— sev=Error status=PUBLISHED
2026-11-20 21:56:08.920 | [FAULT] #2 CLEAR code=0xF0080003 perception::obstacle_avoidance_software_data_error(避障软件或数据异常) inst=— sev=Info rev=2
2026-11-20 21:56:08.978 | [FAULT] #3 ASSERT code=0xF0080003 perception::obstacle_avoidance_software_data_error(避障软件或数据异常) inst=— sev=Error rev=3
2026-11-20 21:56:08.979 | [ACTION] #7267 MOTION TRIGGER action_id=451 target=/cmd/motion/play_cmd fault=0xF0080003 inst=— sev=Error status=PUBLISHED
2026-11-20 21:56:10.224 | [FAULT] #4 CLEAR code=0xF0080003 perception::obstacle_avoidance_software_data_error(避障软件或数据异常) inst=— sev=Info rev=4
2026-11-20 21:56:12.994 | [FAULT] #5 ASSERT code=0xF0090003 imaging::soiling_detection_unavailable(脏污检测结果无效或尚未形成有效结论) inst=— sev=Info rev=5
2026-11-20 21:56:18.619 | [FAULT] #6 CLEAR code=0xF0090003 imaging::soiling_detection_unavailable(脏污检测结果无效或尚未形成有效结论) inst=— sev=Info rev=6
2026-11-20 21:58:00.000 | [FAULT] #7 ASSERT code=0xF0080003 perception::obstacle_avoidance_software_data_error(x) inst=— sev=Error rev=7
"""


def test_startup_glitch_is_labelled_and_a_later_one_is_not():
    t0, tz = B._start({"sortie_start_timestamp": "2026-11-20T21:56:03+08:00"})
    out = B.parse(LOG.rsplit("\n", 2)[0], t0, tz)          # without the late assert
    g = {r["code"]: r for r in out["glitches"]}
    a = g["0xF0080003"]
    assert a["asserts"] == 2 and a["sounds"] == [B.SOUNDS[451]] * 2 and a["first_s"] == 1.7 and a["cleared_s"] == 7.2
    assert a["label"] == "Start-up glitch (harmless)" and "0xF0090003" in g
    later = B.parse(LOG, t0, tz)                           # it came back 2 minutes later and is still on
    row = next(r for r in later["faults"] if r["code"] == "0xF0080003")
    assert row["active"] and not row["startup_glitch"]
    assert [e["kind"] for e in out["events"][:3]] == ["assert", "sound", "clear"]


def test_a_later_short_blip_is_listed_and_the_start_up_part_stays_harmless():
    t0, tz = B._start({"sortie_start_timestamp": "2026-11-20T21:56:03+08:00"})
    log = LOG.rsplit("\n", 2)[0] + "\n" + LOG.splitlines()[-1] + "\n" + \
        "2026-11-20 21:58:01.000 | [FAULT] #8 CLEAR code=0xF0080003 perception::obstacle_avoidance_software_data_error(x) inst=— sev=Info rev=8\n"
    row = next(r for r in B.parse(log, t0, tz)["faults"] if r["code"] == "0xF0080003")
    assert row["startup_glitch"] and row["cleared_s"] == 7.2 and row["later"] == [{"at_s": 117.0, "lasted_s": 1.0}]
