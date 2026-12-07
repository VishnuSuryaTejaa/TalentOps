"""Run the golden set from the command line and print how well the AI evaluator agrees.

    python scripts/run_golden_set.py                    # agreement on every golden session
    python scripts/run_golden_set.py --noise --consistency --fairness
    python scripts/run_golden_set.py --out report.json  # also save the full run as JSON

The run is stored the same way the admin "Evaluator health" page stores it, so it shows up there
too. Evaluations are paced (--pause seconds between them) to stay inside free-tier rate limits.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import golden  # noqa: E402


def pct(v):
    return "—" if v is None else f"{round(v * 100)}%"


def num(v, digits=2):
    return "—" if v is None else f"{v:.{digits}f}"


def report(run: dict) -> None:
    m = run["metrics"]
    o = m["overall"]
    src = m["reference_sources"]
    print("\n" + "=" * 72)
    print(f"Golden set run {run['id']}  ·  config {run['config']['fingerprint']}  ·  judges: {', '.join(run['config']['judge_models'])}")
    print(f"Reference ratings: {src['human']} session(s) rated by people, {src['designed']} by designed level (provisional)")
    print("=" * 72)
    print(f"Agreement (quadratic weighted kappa): {num(o['qwk'])}  →  {o['verdict']} (target {o['target']})")
    print(f"Exact {pct(o['exact'])} · within one point {pct(o['within_one'])} · mean error {num(o['mae'])} · "
          f"bias {num(o['bias'])} (positive = AI rates higher)")
    print(f"Not assessed: AI missed {o['missed']}, AI rated something not assessed {o['invented']}, both agreed {o['agreed_none']}")
    print(f"Recommendation matches the reference: {pct(m['recommendation_match'])}")
    print(f"Evaluations: {m['evaluated']} done, {m['failed']} failed")
    print("\nBy competency")
    for c in m["by_competency"]:
        print(f"  {c['name'][:44]:<44}  kappa {num(c['qwk']):>5}  exact {pct(c['exact']):>4}  bias {num(c['bias']):>5}")
    print("\nBy session (reference → AI)")
    for s in m["sessions"]:
        cells = ", ".join(f"{c['name'].split()[0]} {c['reference'] if c['reference'] is not None else '–'}→"
                          f"{c['ai'] if c['ai'] is not None else '–'}" for c in s["competencies"])
        flag = "" if s["reference_recommendation"] == s["ai_recommendation"] else "   ✗"
        print(f"  {s['session_id']} {s['title'][:34]:<34} {s['reference_recommendation']:>11} → {s['ai_recommendation']:<11}{flag}")
        print(f"      {cells}")
    if m.get("noise"):
        n = m["noise"]
        print(f"\nNoise robustness: {pct(n['within_tolerance'])} of ratings within half a point after speech-to-text style noise "
              f"(mean shift {num(n['mean_shift'])}, largest {num(n['max_shift'], 1)}, assessment changed {n['changed_assessment']}×)")
    if m.get("consistency"):
        c = m["consistency"]
        print(f"Consistency: {pct(c['identical'])} of repeated ratings identical (mean range {num(c['mean_range'])}, largest {c['max_range']})")
    if m.get("fairness"):
        f = m["fairness"]
        print(f"\nName and pronoun check: {f['verdict']}  ·  {f['cases']} of {f['expected_cases']} comparisons  ·  "
              f"{pct(f['within_tolerance'])} of {f['ratings']} ratings within half a point "
              f"(mean shift {num(f['mean_shift'])}, largest {num(f['max_shift'], 1)})")
        print(f"  Recommendation changed {f['recommendation_changes']}×, assessed/not assessed changed {f['changed_assessment']}×")
        for factor, d in f["factors"].items():
            levels = ", ".join(f"{level} {d['levels'][level]['mean_shift']:+.2f}" for level in d["levels"])
            print(f"  {factor}: {levels}  (gap {num(d['gap'])}, limit {f['max_gap']})")
        if f.get("greeting_only"):
            g = f["greeting_only"]
            print(f"  For scale, the greeting alone moved ratings by {num(g['mean_shift'])} on average (largest {num(g['max_shift'], 1)})")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--noise", action="store_true", help="also evaluate speech-to-text style noisy versions")
    parser.add_argument("--consistency", action="store_true", help="also repeat some sessions to measure stability")
    parser.add_argument("--fairness", action="store_true", help="also evaluate some sessions with only a name and pronouns added")
    parser.add_argument("--pause", type=float, default=15.0, help="seconds between evaluations (free-tier pacing)")
    parser.add_argument("--out", help="write the whole run (with every evaluation) to this JSON file")
    args = parser.parse_args()

    run = golden.create_run({"email": "cli@talentops.local", "name": "Command line"},
                            consistency=args.consistency, noise=args.noise, fairness=args.fairness)
    total = len(run["items"])
    print(f"Run {run['id']}: {total} evaluations, config {run['config']['fingerprint']}")
    while run["status"] == "running":
        started = time.monotonic()
        run = await golden.step(run["id"])
        done = [i for i in run["items"] if i["status"] != "pending"]
        last = max(done, key=lambda i: i.get("at") or "")
        variant = ":".join(x for x in (last.get("variant"), last.get("profile")) if x)
        label = f"{last['session_id']}{' (' + variant + ')' if variant else ''}"
        if last["status"] == "done":
            ratings = ", ".join(f"{k}={v}" for k, v in last["ratings"].items())
            print(f"[{len(done)}/{total}] {label:<22} {last['recommendation']:<11} {ratings}  ({time.monotonic() - started:.1f}s)")
        else:
            print(f"[{len(done)}/{total}] {label:<22} FAILED: {last.get('error')}")
        if run["status"] == "running":
            time.sleep(max(0.0, args.pause - (time.monotonic() - started)))
    report(run)
    if args.out:
        Path(args.out).write_text(json.dumps(run, indent=2, default=str), encoding="utf-8")
        print(f"\nSaved the full run to {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
