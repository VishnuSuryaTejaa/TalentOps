"""Prove a coding task's bugs, ladders and features before they can be used in interviews (docs/INTERVIEW_V2_PLAN.md §7).

    python scripts/validate_task.py py-fastapi-orders
    python scripts/validate_task.py --all

Writes app/tasks/<task>/validation.json, tied to the task's fingerprint: any later change to the code,
the tests, the manifest or the forged bugs makes them unusable until the task is validated again.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.workspace import tasks, validation  # noqa: E402


def prove(task_id: str, max_ladders: int = validation.MAX_LADDERS) -> dict:
    """Validate one task, write its validation.json and print what was proved."""
    report = validation.validate(task_id, max_ladders=max_ladders)
    (tasks.TASKS_DIR / task_id / "validation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("\n" + "\n".join(validation.describe(report, tasks.validated_bugs(task_id), tasks.validated_features(task_id))))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("task", nargs="?", help="task id (folder under app/tasks)")
    parser.add_argument("--all", action="store_true", help="validate every task")
    parser.add_argument("--ladders", type=int, default=validation.MAX_LADDERS,
                        help=f"how many ladders to prove at most (default {validation.MAX_LADDERS})")
    args = parser.parse_args()
    ids = tasks.task_ids() if args.all else [args.task] if args.task else []
    if not ids:
        parser.error("give a task id or --all")
    failed = sum(not prove(task_id, args.ladders)["ok"] for task_id in ids)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
