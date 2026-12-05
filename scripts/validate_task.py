"""Prove a coding task's bugs and features before they can be used in interviews (docs/INTERVIEW_V2_PLAN.md §7).

    python scripts/validate_task.py py-fastapi-orders
    python scripts/validate_task.py --all

Writes app/tasks/<task>/validation.json, tied to the task's fingerprint: any later change to the code,
the tests or the manifest makes the bugs unusable until the task is validated again.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.workspace import tasks, validation  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("task", nargs="?", help="task id (folder under app/tasks)")
    parser.add_argument("--all", action="store_true", help="validate every task")
    args = parser.parse_args()
    ids = tasks.task_ids() if args.all else [args.task] if args.task else []
    if not ids:
        parser.error("give a task id or --all")
    failed = 0
    for task_id in ids:
        report = validation.validate(task_id)
        (tasks.TASKS_DIR / task_id / "validation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\n{task_id} v{report['version']} · fingerprint {report['fingerprint'][:12]} · "
              f"{report['tests']['visible']} visible + {report['tests']['hidden']} hidden tests")
        print(f"  clean project: {'passes every test' if report['clean_ok'] else 'FAILS'}")
        for b in report["bugs"]:
            mark = "ok  " if b["ok"] else "FAIL"
            detail = (f"breaks {len(b.get('hidden_failing', []))} hidden test(s); visible tests "
                      f"{'show it' if b.get('visible_failing') else 'pass'}; difficulty {b.get('difficulty')} "
                      f"(estimate {b.get('estimate')})") if b["ok"] else "; ".join(b["issues"])
            print(f"  [{mark}] {b['id']}: {detail}")
        print(f"  ladder {' → '.join(report['ladder'])}: "
              f"{'all together, each fixable alone' if report['combined_ok'] else 'FAILS'}")
        for f in report.get("features") or []:
            print(f"  [{'ok  ' if f['ok'] else 'FAIL'}] feature {f['id']}: "
                  + (f"{len(f['acceptance_tests'])} acceptance test(s), {len(f.get('failing_without') or [])} failing "
                     f"without it; works with the Fix bugs in the code" if f["ok"] else "; ".join(f["issues"])))
            for x in f.get("mutants") or []:
                print(f"      [{'ok  ' if x['ok'] else 'FAIL'}] mutant {x['id']}: "
                      + (f"caught by {', '.join(x['breaks'])}" if x["ok"] else "; ".join(x["issues"])))
        for problem in report["problems"]:
            print(f"  ! {problem}")
        print(f"  usable bugs: {', '.join(tasks.validated_bugs(task_id)) or 'none'}")
        print(f"  usable features: {', '.join(tasks.validated_features(task_id)) or 'none'}")
        failed += not report["ok"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
