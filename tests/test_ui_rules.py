"""The interface rules (README, "Interface rules") hold for every file in frontend/src: scripts/ui_checks.py
passes. A failure lists each file, line and piece of text that broke a rule."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_interface_rules_hold():
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "ui_checks.py")], capture_output=True, text=True)
    assert run.returncode == 0, "\n" + run.stdout + run.stderr
    assert run.stdout.count("PASS") == 12
