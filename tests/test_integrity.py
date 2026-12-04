"""The integrity monitor (app/rooms/integrity.py): the rules that turn what the interview page and the
editor recorded into flags, and the panel staff review. A flag never changes a rating; an open medium
or high flag keeps the report in "needs review" until a person decides, and a decision is reopened if
the flag changes afterwards."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agents.consent_agent import parse_consent_intent
from app.config import settings
from app.main import app
from app.rooms import integrity
from app.rooms import interview_engine as engine
from app.services import doc_store
from app.services import interview_kits as kits
from app.services.database import db
from app.workspace import analytics, controller

ROOM = "room-integrity-1"
PASSWORD = "Test-only-password-123"
T0 = 1_796_000_000_000                         # a moment, in epoch milliseconds


def run(coro):
    return asyncio.run(coro)


def iso(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat()


def flow(*stages):
    """(type, from, to) in seconds after T0; to None while the stage runs."""
    return {"stages": [{"id": f"s{i}", "type": typ, "label": typ.capitalize(), "started_at": iso(T0 + a * 1000),
                        **({"ended_at": iso(T0 + b * 1000)} if b is not None else {})}
                       for i, (typ, a, b) in enumerate(stages)]}


def at(s: float) -> int:
    return T0 + int(s * 1000)


def focus(s, state):
    return {"type": "focus", "state": state, "at_ms": at(s)}


def fullscreen(s, state):
    return {"type": "fullscreen", "state": state, "at_ms": at(s)}


def screen(s, extended):
    return {"type": "screen", "extended": extended, "at_ms": at(s)}


# ── leaving the page or the window ───────────────────────────────────────────

def test_time_away_is_flagged_per_stage_with_the_question_that_was_on_screen():
    transcript = [{"speaker": "interviewer", "turn": 1, "at": iso(at(0))},
                  {"speaker": "candidate", "turn": 1, "at": iso(at(60))},
                  {"speaker": "interviewer", "turn": 2, "at": iso(at(120))}]
    room = [focus(10, "blur"), focus(12, "focus"),            # 2 s: a notification, not counted
            focus(130, "hidden"), focus(142, "visible"),      # 12 s while question 2 was on screen
            focus(700, "blur"), focus(740, "focus"),          # 40 s in the coding stage
            focus(1490, "hidden"), focus(1520, "focus")]      # across the change to Defend: 10 s and 20 s
    out = integrity.build(flow=flow(("talk", 0, 600), ("fix", 600, 1500), ("defend", 1500, 1800)),
                          transcript=transcript, room_events=room, end_ms=at(1800))
    flags = {f["id"]: f for f in out["flags"]}
    assert [f["id"] for f in out["flags"]] == ["away-fix", "away-talk", "away-defend"]     # medium first, then by time
    assert flags["away-talk"]["severity"] == "low" and flags["away-talk"]["count"] == 1
    assert flags["away-talk"]["items"] == [{"at_ms": at(130), "ms": 12_000, "text": "12 s away", "turn": 2}]
    assert flags["away-fix"]["severity"] == "medium"                                      # one absence of 30 s or more
    assert [i["ms"] for i in flags["away-fix"]["items"]] == [40_000, 10_000]
    assert "turn" not in flags["away-fix"]["items"][0]                                    # the replay places these
    assert flags["away-defend"]["severity"] == "low" and flags["away-defend"]["items"][0]["ms"] == 20_000
    assert flags["away-fix"]["fingerprint"] == "medium:2"
    assert out["checks"]["window"] == "recorded" and out["checks"]["focus_events"]


def test_short_or_few_absences_are_not_flagged_and_many_short_ones_add_up():
    fl = flow(("talk", 0, 900))
    few = [focus(10, "hidden"), focus(14, "visible"), focus(50, "blur"), focus(55, "focus")]     # 9 s in all
    assert integrity.build(flow=fl, transcript=[], room_events=few, end_ms=at(900))["flags"] == []
    many = [e for k in range(25) for e in (focus(20 * k, "blur"), focus(20 * k + 5, "focus"))]   # 25 × 5 s
    flag = integrity.build(flow=fl, transcript=[], room_events=many, end_ms=at(900))["flags"][0]
    assert flag["severity"] == "medium" and flag["count"] == 25                           # 2 min in all
    assert len(flag["items"]) == integrity.LISTED and flag["more"] == 25 - integrity.LISTED
    assert flag["summary"] == "25 times, 2 min 5 s in all; the longest 5 s"


def test_an_absence_still_open_says_so_far_only_while_the_interview_runs(monkeypatch):
    room = [focus(100, "hidden")]
    monkeypatch.setattr(integrity, "_now", lambda: dt.datetime.fromtimestamp(at(160) / 1000, dt.timezone.utc))
    live = integrity.build(flow=flow(("talk", 0, None)), transcript=[], room_events=room)
    assert live["flags"][0]["items"][0]["text"] == "1 min away so far" and live["flags"][0]["severity"] == "medium"
    ended = integrity.build(flow=flow(("talk", 0, 130)), transcript=[], room_events=room, end_ms=at(130))
    assert ended["flags"][0]["items"][0]["text"] == "30 s away"


# ── full screen and a second screen ──────────────────────────────────────────

def test_time_out_of_full_screen_counts_only_after_they_first_entered_it():
    def check(room):
        return integrity.build(flow=flow(("talk", 0, 600), ("fix", 600, 1500)), transcript=[], room_events=room,
                               end_ms=at(1500))
    out = check([fullscreen(599, "off"),                                     # as they arrived: not yet asked
                 fullscreen(610, "on"), fullscreen(700, "off"), fullscreen(702, "on"),     # 2 s: Esc by mistake
                 fullscreen(900, "off"), fullscreen(920, "on")])                         # 20 s
    flag = out["flags"][0]
    assert (flag["id"], flag["severity"], flag["count"], flag["items"][0]["ms"]) == ("fullscreen", "medium", 1, 20_000)
    assert out["checks"]["fullscreen"] == "used"
    assert check([fullscreen(610, "on"), fullscreen(700, "off"), fullscreen(705, "on")])["flags"][0]["severity"] == "low"
    assert check([fullscreen(610, "on"), fullscreen(1000, "off")])["flags"][0]["items"][0]["ms"] == 500_000   # never returned
    for room, status in (([], "not recorded"), ([fullscreen(600, "off")], "never"), ([fullscreen(601, "refused")], "refused"),
                         ([fullscreen(601, "unavailable")], "unavailable"), ([fullscreen(610, "on")], "used")):
        out = check(room)
        assert out["checks"]["fullscreen"] == status and out["flags"] == []
    no_fix = integrity.build(flow=flow(("talk", 0, 60)), transcript=[], room_events=[fullscreen(10, "off")], end_ms=at(60))
    assert no_fix["checks"]["fullscreen"] is None and no_fix["flags"] == []


def test_a_second_screen_is_flagged_and_a_browser_that_cant_tell_is_said_so():
    def check(room):
        return integrity.build(flow=flow(("talk", 0, 900)), transcript=[], room_events=room, end_ms=at(900))
    out = check([screen(1, False), screen(300, True), screen(400, False)])
    flag = out["flags"][0]
    assert (flag["id"], flag["severity"]) == ("screen", "medium")
    assert flag["items"][0]["text"] == "1 min 40 s with a second screen" and "from the start" not in flag["summary"]
    assert out["checks"]["screen"] == "checked"
    assert check([screen(1, True)])["flags"][0]["summary"].endswith("to a second screen from the start")
    assert check([screen(1, None)])["checks"]["screen"] == "unsupported" and check([screen(1, None)])["flags"] == []
    assert check([screen(1, False)])["checks"]["screen"] == "checked" and check([screen(1, False)])["flags"] == []


# ── the editor: where pasted and inserted text came from ─────────────────────

START = {"shop/pricing.py": "BULK = 1000\n\n\ndef price(subtotal):\n    if subtotal > BULK:\n        return subtotal * 0.9\n"
                            "    return subtotal\n"}
TICKET = "Discount boundary\nAn order of exactly 1000 gets no bulk discount, but our terms say it should."
REPLY = "Look at the comparison in price(): if subtotal >= BULK: would include an order of exactly 1000."
FROM_A_FORUM = "\n".join(f"def helper_{i}(value):  # copied from a forum answer {i}" for i in range(6))


class Editor:
    """The editor's events as the timeline gives them, keeping the file's text to place each change."""

    def __init__(self) -> None:
        self.text, self.line = START["shop/pricing.py"], []

    def change(self, s, o, removed, text, **extra):
        self.line.append({"type": "edit", "path": "shop/pricing.py", "src": "client", "at_ms": at(s),
                          "changes": [{"o": o, "l": removed, "x": text}], **extra})
        self.text = self.text[:o] + text + self.text[o + removed:]

    def paste(self, s, text, o=None):
        self.change(s, len(self.text) if o is None else o, 0, text)
        self.line.append({"type": "paste", "path": "shop/pricing.py", "src": "client", "at_ms": at(s) + 4,
                          "chars": len(text), "lines": text.count("\n") + 1})

    def cut(self, s, text):
        self.change(s, self.text.index(text), len(text), "")


def test_pastes_are_told_apart_by_where_their_text_came_from_and_fast_text_is_caught():
    ed = Editor()
    body = "    if subtotal > BULK:\n        return subtotal * 0.9\n    return subtotal\n"
    ed.paste(10, "\n" + FROM_A_FORUM)                                   # from outside: 6 lines
    ed.paste(20, "def price(subtotal):\n    if subtotal > BULK:\n")    # a copy of their own code
    ed.paste(30, "if subtotal >= BULK:")                               # from the assistant's reply
    ed.paste(40, "https://example.com/x")                              # from outside, but small
    ed.cut(50, body)
    ed.paste(55, body)                                                 # cut and pasted back
    ed.cut(60, "\n" + FROM_A_FORUM)
    ed.change(61, len(ed.text), 0, "\n" + FROM_A_FORUM)                # moved back without a paste (dragged)
    ed.change(62, len(ed.text), 0, "\n# an undo or redo brings back text from before: never new text\n", u=1)
    ed.change(70, len(ed.text), 0, "\nRATES = {'gold': 0.85, 'silver': 0.9, 'bronze': 0.95, 'staff': 0.7}  # x\n")
    ed.change(80, len(ed.text), 0, "\n" + "# the assistant's suggested change, applied by the candidate. " * 2, by="assistant")
    for k in range(160):                                               # 160 characters in 8 s
        ed.change(100 + k * 0.05, len(ed.text), 0, "a")
    for k in range(60):                                                # 60 characters in 30 s: ordinary typing
        ed.change(200 + k * 0.5, len(ed.text), 0, "b")
    ed.line.append({"type": "paste", "path": "shop/pricing.py", "src": "client", "at_ms": at(300), "chars": 90, "lines": 2})
    ed.line.sort(key=lambda e: e["at_ms"])

    ws = integrity.inserts(START, ed.line, tickets=[TICKET], assistant=[(at(25), REPLY)])
    assert [p["source"] for p in ws["pastes"]] == ["outside", "workspace", "assistant", "outside", "workspace", "unknown"]
    assert ws["pastes"][0]["chars"] == len(FROM_A_FORUM) + 1 and ws["pastes"][0]["lines"] == 7
    assert [a["at_ms"] for a in ws["appeared"]] == [at(70)]             # not the move, the undo or the assistant's change
    assert len(ws["bursts"]) == 1 and ws["bursts"][0]["chars"] == integrity.BURST_CHARS

    flags = {f["id"]: f for f in integrity.build(flow=flow(("fix", 0, 900)), transcript=[], room_events=[],
                                                ws=ws, end_ms=at(900))["flags"]}
    assert set(flags) == {"paste", "typing"}
    paste = flags["paste"]                                             # the small one isn't listed
    assert paste["severity"] == "medium" and paste["count"] == 1 and paste["items"][0]["file"] == "shop/pricing.py"
    assert paste["items"][0]["text"] == f"7 lines ({len(FROM_A_FORUM) + 1} characters) into shop/pricing.py"
    typing = flags["typing"]
    assert typing["severity"] == "medium" and [i["at_ms"] for i in typing["items"]] == [at(70), at(100)]
    assert typing["items"][1]["text"].startswith("150 characters typed in")
    assert typing["summary"].startswith("1 insert of text from outside") and "1 burst of typing" in typing["summary"]

    sources = analytics._pastes([], ws["pastes"])
    assert sources["count"] == 6 and sources["sources"] == {"outside": 2, "assistant": 1, "workspace": 2}


def test_text_from_the_tickets_or_a_deleted_file_isnt_from_outside():
    changed = START["shop/pricing.py"] + "\n# keep the old rounding for invoices issued before April, per finance\n"
    line = [{"type": "edit", "path": "notes.md", "src": "client", "at_ms": at(5), "changes": [{"o": 0, "l": 0, "x": TICKET}]},
            {"type": "paste", "path": "notes.md", "src": "client", "at_ms": at(5) + 3, "chars": len(TICKET), "lines": 2},
            {"type": "reload", "path": "shop/pricing.py", "src": "client", "at_ms": at(7), "content": changed},
            {"type": "delete", "path": "shop/pricing.py", "src": "client", "at_ms": at(9)},
            {"type": "edit", "path": "notes.md", "src": "client", "at_ms": at(12), "changes": [{"o": 0, "l": 0, "x": changed}]}]
    ws = integrity.inserts(START, line, tickets=[TICKET])
    assert [p["source"] for p in ws["pastes"]] == ["workspace"] and ws["appeared"] == []
    del line[3]                                                        # had the file stayed, it'd be a copy of it
    assert integrity.inserts(START, line, tickets=[TICKET])["appeared"] == []
    ws = integrity.inserts(START, line[:2] + line[3:], tickets=[TICKET])           # text never seen here
    assert [a["at_ms"] for a in ws["appeared"]] == [at(12)]


# ── the explanation gap ──────────────────────────────────────────────────────

def test_strong_work_they_could_not_explain_is_the_one_high_flag():
    detailed = [
        {"competency_id": "task.debugging", "name": "Debugging", "parts": {"tests": 4, "defend": 1}},
        {"competency_id": "task.testing", "name": "Testing", "parts": {"tests": None, "defend": 1.5}},
        {"competency_id": "task.reading", "name": "Reading code", "parts": {"tests": 3, "defend": 2}},   # 1 apart
        {"competency_id": "communication", "name": "Communication", "score": 1},
    ]
    out = integrity.build(flow=flow(("talk", 0, 60)), transcript=[], room_events=[focus(5, "hidden"), focus(20, "visible")],
                          detailed=detailed, end_ms=at(60))
    gap = out["flags"][0]
    assert (gap["id"], gap["severity"]) == ("gap", "high") and out["flags"][1]["id"] == "away-talk"
    assert [i["text"] for i in gap["items"]] == ["Debugging: the tests measured 4/4, the Defend answers 1/4",
                                                 "Testing: the tests' best rating was 4/4, the Defend answers 1.5/4"]
    assert all(i["section"] == "stage-defend" for i in gap["items"]) and out["checks"]["explanation"] == "checked"
    weak = [{"competency_id": "task.x", "name": "X", "parts": {"tests": 2, "defend": 0}}]          # not strong work
    assert integrity.build(flow=None, transcript=[], room_events=[], detailed=weak, end_ms=T0)["flags"] == []


# ── the panel: the candidate's page sends, staff read and decide ─────────────

def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _room(state=None, started_ms=0, ended_ms=None):
    session = {"state": state, "ended_at": iso(ended_ms) if ended_ms else None, "transcript": [],
               "stages": {"stages": [{"id": "s0", "type": "talk", "label": "Talk", "started_at": iso(started_ms)}]}}
    db._in_memory["interview_rooms"] = [{"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1",
                                         "status": "IN_PROGRESS", "metadata": {"session": session} if state else {}}]


def test_the_panel_end_to_end_and_a_decision_reopens_when_the_flag_changes():
    client, url, now = TestClient(app), f"/api/rooms/{ROOM}/integrity", int(time.time() * 1000)
    batch = {"client_id": "page-abc123", "seq": 1, "sent_at": now,
             "events": [{"type": "screen", "extended": False, "t": now - 60_000},
                        {"type": "focus", "state": "hidden", "t": now - 50_000},
                        {"type": "focus", "state": "visible", "t": now - 10_000}]}
    _room()
    assert client.post(url + "/events", json=batch).status_code == 409                   # not started
    _room("ACTIVE", now - 120_000)
    for bad in ([{"type": "keylogger", "t": 1}], [{"type": "fullscreen", "state": "maybe", "t": 1}]):
        assert client.post(url + "/events", json={**batch, "events": bad}).status_code == 422
    assert client.post(url + "/events", json=batch).json() == {"stored": 3}

    assert client.get(url).status_code == 401                                              # staff only
    recruiter, manager = _login(client, "recruiter@talentops.local"), _login(client, "manager@talentops.local")
    rep = client.get(url, headers=recruiter).json()
    assert rep["live"] and rep["summary"] == {"open": 1, "open_low": 0, "confirmed": 0, "needs_review": True}
    flag = rep["flags"][0]
    assert (flag["id"], flag["severity"], flag["status"]) == ("away-talk", "medium", "open")
    assert flag["items"][0]["text"] == "40 s away" and rep["checks"]["screen"] == "checked"

    cleared = client.post(url + "/away-talk", headers=manager,
                          json={"decision": "cleared", "note": "Their connection dropped; they said so at once."}).json()
    assert cleared["summary"]["needs_review"] is False and cleared["flags"][0]["status"] == "cleared"
    review = cleared["flags"][0]["review"]
    assert review["note"].startswith("Their connection") and review["by"]["role"] == "hiring_manager"
    assert set(review["by"]) == {"name", "role"} and not review["stale"]
    stored = doc_store.get_doc(integrity.REVIEWS, f"iv:{ROOM}:away-talk")
    assert "@" not in json.dumps(stored)                                                   # no email kept

    later = {**batch, "seq": 2, "events": [{"type": "focus", "state": "blur", "t": now - 8_000},
                                           {"type": "focus", "state": "focus", "t": now - 4_000}]}
    assert client.post(url + "/events", json=later).json() == {"stored": 2}
    flag = client.get(url, headers=manager).json()["flags"][0]
    assert flag["count"] == 2 and flag["status"] == "open" and flag["review"]["stale"]    # changed since the decision

    confirmed = client.post(url + "/away-talk", headers=manager, json={"decision": "confirmed"}).json()
    assert confirmed["summary"] == {"open": 0, "open_low": 0, "confirmed": 1, "needs_review": False}
    undone = client.post(url + "/away-talk", headers=recruiter, json={"decision": "open"}).json()
    assert undone["flags"][0]["review"] is None and undone["summary"]["needs_review"]
    assert client.post(url + "/screen", headers=manager, json={"decision": "cleared"}).status_code == 404
    assert client.post(url + "/away-talk", headers=manager, json={"decision": "ignore"}).status_code == 422
    assert client.post(url + "/away-talk", json={"decision": "cleared"}).status_code == 401

    _room("ENDED", now - 120_000, ended_ms=now - 30_000)       # the last batch, sent as the page closes
    assert client.post(url + "/events", json={**batch, "seq": 3}).status_code == 200
    _room("ENDED", now - 400_000, ended_ms=now - 200_000)      # but not long after
    assert client.post(url + "/events", json={**batch, "seq": 4}).status_code == 410


# ── through a real coding stage ──────────────────────────────────────────────

FIX_ROOM = "room-integrity-fix"


@pytest.fixture
def coding_stage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(controller, "MIN_SUBMIT_INTERVAL_S", 0)
    monkeypatch.setattr(controller, "MIN_TEST_INTERVAL_S", 0)

    async def next_question(**kwargs):
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Thanks.", "follow_up": ""}

    async def no_audio(text):
        return {}

    async def same(template, resume, role):
        return template
    monkeypatch.setattr("app.agents.interviewer.kit_turn", next_question)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same)
    monkeypatch.setattr(engine, "_speech", no_audio)
    db._in_memory["interview_rooms"] = [{
        "room_id": FIX_ROOM, "candidate_id": "cand-1", "interview_id": "iv-2", "room_url": "", "status": "SCHEDULED",
        "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "candidate_name": "Asha Rao",
                     "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 15,
                     "kit": kits.general_copy("Backend Engineer"), "template": "coding_15", "task_id": "py-fastapi-orders"}}]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API."}]
    r = run(engine.start(FIX_ROOM, consented=True))
    while r["status"] == "active" and r["stage"]["type"] == "talk":
        r = run(engine.answer(FIX_ROOM, r["turn"], "An answer with a concrete example of my own work."))
    assert r["stage"]["type"] == "fix"
    return {"X-Workspace-Token": r["workspace"]["token"]}


def test_a_paste_from_outside_in_the_coding_stage_reaches_the_panel_and_the_report(coding_stage):
    client, now = TestClient(app), int(time.time() * 1000)
    base = f"/api/rooms/{FIX_ROOM}"
    source = client.get(base + "/workspace/file", params={"path": "shop/pricing.py"}, headers=coding_stage).json()["result"]["content"]
    batch = {"client_id": "editor-abc123", "seq": 1, "sent_at": now, "events": [
        {"type": "open", "t": now - 5_000, "path": "shop/pricing.py"},
        {"type": "edit", "t": now - 4_000, "path": "shop/pricing.py", "v": 2,
         "changes": [{"o": len(source.encode("utf-16-le")) // 2, "l": 0, "x": "\n" + FROM_A_FORUM}]},
        {"type": "paste", "t": now - 3_996, "path": "shop/pricing.py", "chars": len(FROM_A_FORUM) + 1, "lines": 7}]}
    assert client.post(base + "/workspace/events", headers=coding_stage, json=batch).status_code == 200

    rep = client.get(base + "/integrity", headers=_login(client, "manager@talentops.local")).json()
    paste = next(f for f in rep["flags"] if f["id"] == "paste")
    assert paste["severity"] == "medium" and paste["items"][0]["file"] == "shop/pricing.py"
    assert rep["checks"]["editor"] == "checked" and rep["fix_began_ms"] and rep["summary"]["needs_review"]
    behavior = run(engine.replay_data(FIX_ROOM, summary=True))["behavior"]
    assert behavior["pastes"]["sources"] == {"outside": 1, "assistant": 0, "workspace": 0}


# ── what the candidate agrees to ─────────────────────────────────────────────

def test_the_sentence_the_lobby_sends_with_consent_is_still_a_yes():
    page = (Path(__file__).resolve().parent.parent / "frontend/src/components/InterviewRoom.jsx").read_text()
    sentence = re.search(r"const CONSENT_TEXT = '([^']+)'", page).group(1)
    assert "integrity" in sentence and parse_consent_intent(sentence)
