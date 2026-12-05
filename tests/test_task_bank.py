"""Task bank: the candidate never sees hidden tests or answers, bugs apply exactly, and only bugs the
validator has proved for this exact version of a task can be used. The validation runs the task's
real tests in a temporary folder (a few seconds)."""
from __future__ import annotations

import json
import shutil

import pytest

from app.workspace import tasks, validation

TASK = "py-fastapi-orders"


def test_the_candidate_workspace_has_the_bugs_but_no_answers():
    files = tasks.workspace_files(TASK, ["bulk-discount-threshold"])
    assert "if subtotal > BULK_DISCOUNT_THRESHOLD" in files["shop/pricing.py"]        # the bug is injected
    assert "tests/test_orders.py" in files and not any(f.startswith(tasks.HIDDEN_DIR) for f in files)
    assert not any(name.endswith(("manifest.json", "validation.json", "assistant_policy.json")) for name in files)
    assert tasks.ticket(TASK, "refund-summary-cache") == {
        "title": "Refunds don't show on the order", "body": tasks.bug(TASK, "refund-summary-cache")["ticket"]["body"]}
    grading = tasks.grading_files(TASK, {**files, "tests/test_orders.py": "def test_cheat(): pass",
                                         "conftest.py": "import pytest  # could rewrite results",
                                         "pyproject.toml": "[tool.pytest.ini_options]\naddopts = '-p cheat'",
                                         "shop/sitecustomize.py": "x = 1", "shop/evil.pth": "import os"})
    assert grading["tests/test_orders.py"].startswith("def order(")                  # official visible tests restored
    assert "conftest.py" not in grading and "shop/sitecustomize.py" not in grading and "shop/evil.pth" not in grading
    assert grading["pyproject.toml"] == tasks.repo_files(TASK)["pyproject.toml"]     # official test settings
    assert any(f.startswith(tasks.HIDDEN_DIR) for f in grading)


def test_bug_edits_must_match_exactly_once():
    repo = tasks.repo_files(TASK)
    with pytest.raises(tasks.TaskError, match="0 times"):
        tasks.apply_bugs(repo, [{"id": "x", "edits": [{"file": "shop/pricing.py", "find": "not there", "replace": "y"}]}])
    with pytest.raises(tasks.TaskError, match="2 times"):
        tasks.apply_bugs(repo, [{"id": "x", "edits": [{"file": "shop/money.py", "find": "ROUND_HALF_UP", "replace": "y"}]}])


def test_only_bugs_validated_for_this_version_can_be_used(monkeypatch):
    assert tasks.validated_bugs(TASK) == ["bulk-discount-threshold", "rounding-half-up", "refund-summary-cache"]
    monkeypatch.setattr(tasks, "fingerprint", lambda task_id: "changed-since-validation")
    assert tasks.validated_bugs(TASK) == []
    with pytest.raises(tasks.TaskError, match="haven't been validated"):
        tasks.workspace_files(TASK, ["rounding-half-up"])


def test_the_shipped_task_validates_and_its_record_is_current():
    report = validation.validate(TASK)
    assert report["ok"] and report["tests"] == {"visible": 4, "hidden": 10, "acceptance": 5}
    assert {b["id"]: len(b["hidden_failing"]) for b in report["bugs"]} == {
        "bulk-discount-threshold": 2, "rounding-half-up": 2, "refund-summary-cache": 2}
    assert tasks.validation(TASK)["fingerprint"] == tasks.fingerprint(TASK)       # validation.json is up to date


@pytest.fixture
def scratch_task(tmp_path, monkeypatch):
    """A copy of the task whose manifest a test can change."""
    shutil.copytree(tasks.TASKS_DIR / TASK, tmp_path / TASK)
    monkeypatch.setattr(tasks, "TASKS_DIR", tmp_path)
    path = tmp_path / TASK / "manifest.json"

    def edit(change):
        m = json.loads(path.read_text())
        change(m)
        path.write_text(json.dumps(m))
        tasks._manifest.cache_clear()
    yield edit
    tasks._manifest.cache_clear()


def test_the_validator_rejects_bugs_that_dont_behave_as_declared(scratch_task):
    def break_bugs(m):
        m["bugs"][0]["edits"] = [{"file": "shop/pricing.py", "find": 'TAX_RATE = Decimal("0.18")',
                                  "replace": 'TAX_RATE = Decimal("0.18")  # harmless'}]   # breaks nothing
        m["bugs"][1]["hidden_tests"] = ["test_tax_rounds_half_up_in_rupees"]          # under-declared
        m["bugs"][2]["visible_fails"] = True                                           # wrong ticket claim
    scratch_task(break_bugs)
    report = validation.validate(TASK)
    issues = {b["id"]: " ".join(b["issues"]) for b in report["bugs"]}
    assert not report["ok"] and report["clean_ok"]
    assert "no hidden test fails" in issues["bulk-discount-threshold"]
    assert "declared ['test_tax_rounds_half_up_in_rupees']" in issues["rounding-half-up"]
    assert "the ticket says they fail" in issues["refund-summary-cache"]
