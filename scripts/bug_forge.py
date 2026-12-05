"""Bug Forge: new bugs for a coding task, generated, proved and ticketed (docs/INTERVIEW_V2_PLAN.md §7).

    python scripts/bug_forge.py forge py-fastapi-orders              # add bugs to forge.json, then validate
    python scripts/bug_forge.py forge py-fastapi-orders --dry-run    # only try the candidates
    python scripts/bug_forge.py forge py-fastapi-orders --propose 6  # also ask the AI for bugs
    python scripts/bug_forge.py reticket py-fastapi-orders forge-api-constant-83b739   # a ticket, written again
    python scripts/bug_forge.py calibrate py-fastapi-orders          # solve rates from graded interviews
    python scripts/bug_forge.py calibrate py-fastapi-orders --from rooms.json
    python scripts/bug_forge.py show py-fastapi-orders

`forge` needs a Groq key for the tickets (the app's own settings). It runs the task's code with each
candidate bug in a temporary folder, with the local runner and no secrets; bugs the AI proposes are
screened before they run (no imports, files, processes or network). Review forge.json's changes before
committing them: once validated, committed bugs go into interviews. A ticket the review finds wrong can be
written again with `reticket` (its bug and checks stay the same); the task is then validated again.

`calibrate` reads graded interviews from the database the app is configured with (or a JSON export of
interview_rooms rows) and writes calibration.json, which isn't part of the task's fingerprint: the
calibration can be refreshed without proving the task again.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.workspace import forge, tasks, validation  # noqa: E402
from validate_task import prove  # noqa: E402


def _forge(args: argparse.Namespace) -> int:
    before = len((tasks.forge_record(args.task) or {}).get("bugs") or [])
    report = asyncio.run(forge.run(args.task, propose_n=args.propose, limit=args.limit, write=not args.dry_run,
                                   log=lambda line: print(line, flush=True)))
    obs = report["observations"]
    print(f"\n{report['candidates']} candidates tried, {len(report['kept'])} passed the tests"
          + ("" if args.dry_run else f", {len(report['added'])} added to forge.json ({before} were there before)"))
    for b in report["added"]:
        print(f"  + {b['id']}  difficulty {b['difficulty']}  {b['title']}\n      ticket: {b['ticket']['title']}")
    if args.dry_run:
        for cid in report["kept"]:
            o = obs[cid]
            print(f"  ~ {cid}: breaks {', '.join(o['hidden'])}" + (f"; visible {', '.join(o['visible'])}" if o["visible"] else ""))
    for d in report["dropped"]:
        print(f"  - {d['id']}: no ticket ({d['reason']})")
    reasons = Counter(r["reason"].split(" (")[0].split(":")[0] for r in report["rejected"])
    print("Set aside: " + "; ".join(f"{reason} ({n})" for reason, n in reasons.most_common()))
    if args.verbose:
        for r in report["rejected"]:
            print(f"  · {r['description']}: {r['reason']}")
    if args.dry_run or not report["added"]:
        return 0
    print("\nValidating the task with its new bugs…", flush=True)
    return 0 if prove(args.task, args.ladders)["ok"] else 1


def _reticket(args: argparse.Namespace) -> int:
    result = asyncio.run(forge.reticket(args.task, args.bugs, log=lambda line: print(line, flush=True)))
    if not any(why == "" for why in result.values()):
        return 1
    print("\nValidating the task with its new tickets…", flush=True)
    return 0 if prove(args.task, args.ladders)["ok"] else 1


async def _rooms() -> list[dict]:
    from app.services.database import db
    return await db.select("interview_rooms", "room_id,metadata")


def _calibrate(args: argparse.Namespace) -> int:
    if args.source:
        data = json.loads(Path(args.source).read_text(encoding="utf-8"))
        rows = data.get("rows", data) if isinstance(data, dict) else data
    else:
        rows = asyncio.run(_rooms())
    result = forge.calibrate(args.task, forge.solve_records(rows))
    forge.save(args.task, tasks.CALIBRATION_FILE, result)
    print(f"{args.task}: {result['attempts']} tickets reached in {result['interviews']} graded interview(s)")
    for bug_id, c in sorted(result["bugs"].items()):
        moved = f" → plays like {c['difficulty']}" if c["difficulty"] and c["difficulty"] != c["declared"] else ""
        print(f"  {bug_id}: fixed {c['solved']} of {c['attempts']} (difficulty {c['declared']}{moved})"
              + (f"  RETIRED: {c['reason']}" if c["retired"] else ""))
    if not result["bugs"]:
        print("  No graded interview has used this task yet.")
    return 0


def _show(args: argparse.Namespace) -> int:
    s = tasks.summary(args.task)
    print(f"{s['title']} ({s['id']} v{s['version']} · {s['fingerprint']}): tickets at difficulties {s['slots']}, "
          f"{s['ladders']['usable']} of {s['ladders']['validated']} proved ladders usable")
    for b in sorted(s["bugs"], key=lambda b: (b["difficulty"], b["source"] != "manual", b["id"])):
        solves = b["solves"] or {}
        print(f"  d{b['difficulty']} {'own   ' if b['source'] == 'manual' else 'forged'} {b['id']}: {b['ticket_title']}"
              f"  [{'validated' if b['validated'] else 'NOT validated'}, in {b['in_ladders']} ladder(s)"
              + (f", fixed {solves['solved']} of {solves['attempts']}" if solves else "")
              + (", RETIRED" if solves.get("retired") else "") + "]")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("forge", help="generate, prove and ticket new bugs, then validate the task")
    f.add_argument("task")
    f.add_argument("--propose", type=int, default=0, metavar="N", help="also ask the AI for N bugs")
    f.add_argument("--limit", type=int, default=16, help="new bugs to add at most (default 16)")
    f.add_argument("--ladders", type=int, default=validation.MAX_LADDERS, help="ladders to prove at most")
    f.add_argument("--dry-run", action="store_true", help="try the candidates; write nothing, no tickets")
    f.add_argument("--verbose", action="store_true", help="list every candidate set aside, and why")
    r = sub.add_parser("reticket", help="write forged bugs' tickets again, then validate the task")
    r.add_argument("task")
    r.add_argument("bugs", nargs="+", metavar="bug-id")
    r.add_argument("--ladders", type=int, default=validation.MAX_LADDERS, help="ladders to prove at most")
    c = sub.add_parser("calibrate", help="solve rates from graded interviews → calibration.json")
    c.add_argument("task")
    c.add_argument("--from", dest="source", help="a JSON export of interview_rooms rows instead of the database")
    s = sub.add_parser("show", help="the task's bugs, where they came from, and how they've played")
    s.add_argument("task")
    args = parser.parse_args()
    if args.task not in tasks.task_ids():
        parser.error(f"unknown task {args.task}; tasks: {', '.join(tasks.task_ids())}")
    return {"forge": _forge, "reticket": _reticket, "calibrate": _calibrate, "show": _show}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
