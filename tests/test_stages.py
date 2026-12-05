"""Stage engine: templates, timers, time rollover, the capped total, work ladders and resuming.
Every function takes the clock explicitly, so these tests need no waiting and no mocks."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from app.rooms import stages

T0 = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.timezone.utc)


def at(minutes: int, seconds: int = 0) -> dt.datetime:
    return T0 + dt.timedelta(minutes=minutes, seconds=seconds)


def test_templates_add_up_and_formats_run_once_their_stages_are_built():
    for tid in stages.TEMPLATES:
        assert stages.build(tid, 30)["total_s"] == stages.duration_of(tid, 30) * 60
    assert stages.stage_minutes("qa", 30) == [("talk", 28), ("close", 2)]
    assert stages.stage_minutes("qa", 10) == [("talk", 9), ("close", 1)]          # fixed parts shrink on short interviews
    assert stages.stage_minutes("screen_30", 45) == [("talk", 7), ("fix", 15), ("defend", 6), ("close", 2)]
    assert stages.duration_of("screen_30", 45) == 30 and stages.duration_of("qa", 45) == 45
    assert stages.is_available("qa") and stages.is_available("screen_30") and stages.is_available("demo_15")
    assert stages.missing_capabilities("standard_60") == [] and stages.is_available("standard_60")
    assert stages.resolve("standard_60") == "standard_60" and stages.resolve("coding_30") == "coding_30"   # retired, still runs
    assert stages.replaced_by("coding_30") == "screen_30" and stages.replaced_by("screen_30") is None
    assert stages.TEMPLATES["screen_30"]["task"] == stages.TEMPLATES["demo_15"]["task"] == "py-fastapi-orders"
    assert stages.TEMPLATES["standard_60"]["task"] == "py-fastapi-orders"
    assert stages.items_of("standard_60", "read") == 2 and stages.items_of("standard_60", "build") == 1
    assert stages.uses_task("standard_60") and not stages.uses_task("qa")
    catalog = {c["id"]: c for c in stages.catalog(20)}
    assert "coding_30" not in catalog and "practice_build" not in catalog                # retired; internal
    assert catalog["standard_60"]["available"] and not catalog["standard_60"].get("waiting_for")
    assert catalog["qa"]["available"] and [s["minutes"] for s in catalog["qa"]["stages"]] == [18, 2]
    assert [s["label"] for s in catalog["standard_60"]["stages"]] == ["Talk", "Read", "Fix", "Build", "Defend", "Close"]
    with pytest.raises(ValueError):
        stages.build("unknown")


def test_unused_time_rolls_over_and_the_total_is_capped():
    st = stages.begin(stages.build("screen_30"), T0)
    assert stages.current(st)["type"] == "talk" and stages.time_left(st, T0) == 7 * 60
    fix = stages.complete(st, at(5), "required_done")                 # Talk finished 2 minutes early
    assert fix["type"] == "fix" and fix["carry_s"] == 120 and stages.time_left(st, at(5)) == 17 * 60
    defend = stages.complete(st, at(23), "time_up")                   # a late transition: Fix was due at 22:00
    assert defend["carry_s"] == -60 and stages.time_left(st, at(23)) == 5 * 60   # Defend absorbs it, Close keeps 2 min
    stages.complete(st, at(28), "required_done")
    assert stages.time_left(st, at(28)) == 120 == stages.total_left(st, at(28))
    assert stages.complete(st, at(29), "candidate_done") is None and stages.finished(st)
    assert [e["event"] for e in st["log"]].count("stage_started") == 4
    assert [s["end_reason"] for s in st["stages"]] == ["required_done", "time_up", "required_done", "candidate_done"]


def test_a_late_stage_gets_a_minimum_but_never_runs_past_the_hard_end():
    st = stages.begin(stages.build("qa", 10), T0)                    # Talk 9 · Close 1
    stages.complete(st, at(9, 50), "time_up")
    assert stages.time_left(st, at(9, 50)) == 10


def test_fix_is_a_ladder_unlocked_by_success_or_by_the_time_box():
    st = stages.begin(stages.build("screen_30"), T0)
    stages.complete(st, at(7), "required_done")                       # Fix: 15 minutes, 3 bugs, 5-minute boxes
    fix = stages.current(st)
    assert [i["status"] for i in fix["items"]] == ["active", "locked", "locked"]
    stages.item_done(st, at(9), "fix-1")                              # bug 1 fixed after 2 minutes: bug 2 opens now
    assert [i["status"] for i in fix["items"]] == ["done", "active", "locked"]
    assert stages.tick(st, at(13)) == []                              # bug 2's box runs until 14:00
    log = stages.tick(st, at(14, 30))
    assert [e["event"] for e in log] == ["item_timed_out", "item_unlocked"] and log[0]["at"] == at(14).isoformat()
    assert [i["status"] for i in fix["items"]] == ["done", "timed_out", "active"]
    with pytest.raises(ValueError):
        stages.item_done(st, at(15), "fix-2")                         # only the active item can be completed
    # Nobody touches the room until after Fix's deadline (22:00): it times out then, and Defend starts at 22:00.
    stages.tick(st, at(23))
    assert stages.current(st)["type"] == "defend" and stages.current(st)["started_at"] == at(22).isoformat()
    assert fix["end_reason"] == "time_up" and fix["items"][2]["status"] == "timed_out"


def test_finishing_every_item_ends_the_stage_and_rolls_the_time_over():
    st = stages.begin(stages.build("demo_15"), T0)                   # Talk 3 · Fix 7 (one bug) · Defend 4 · Close 1
    stages.complete(st, at(3), "required_done")
    defend = stages.item_done(st, at(6), "fix-1")
    assert defend["type"] == "defend" and defend["carry_s"] == 4 * 60 and stages.time_left(st, at(6)) == 8 * 60
    with pytest.raises(ValueError):
        stages.item_done(st, at(7), "fix-1")                          # no work stage is active any more


def test_conversation_stages_are_left_to_the_interview_engine():
    st = stages.begin(stages.build("qa", 20), T0)
    assert stages.tick(st, at(40)) == [] and stages.current(st)["type"] == "talk"
    assert stages.time_left(st, at(40)) == 0


def test_ending_early_closes_open_stages_and_the_state_survives_storage():
    st = json.loads(json.dumps(stages.begin(stages.build("qa", 20), T0)))   # saved in the room, read back on resume
    assert stages.current(st)["type"] == "talk" and stages.time_left(st, at(10)) == 8 * 60
    stages.end(st, at(12), "candidate_ended")
    assert [s["status"] for s in st["stages"]] == ["done", "skipped"] and stages.finished(st)
    assert st["log"][-1] == {"at": at(12).isoformat(), "event": "interview_ended", "reason": "candidate_ended"}
    stages.end(st, at(13), "again")                                   # idempotent
    assert st["log"][-1]["at"] == at(12).isoformat()
    view = stages.timeline(st, at(13))
    assert view[0]["used_s"] == 12 * 60 and view[0]["end_reason"] == "candidate_ended" and view[1]["status"] == "skipped"
    never = stages.build("qa", 20)
    stages.end(never, at(1), "consent_denied")                        # never started
    assert [s["status"] for s in never["stages"]] == ["skipped", "skipped"]
