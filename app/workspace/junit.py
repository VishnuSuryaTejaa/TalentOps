"""Test results from pytest's JUnit XML report (the same format most test runners can write)."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

MAX_REPORT_BYTES = 2_000_000


def parse_junit(xml_text: str) -> list[dict[str, Any]]:
    """[{name, suite, module, passed, skipped, error, message}] for every test case. `suite` is the
    top-level test folder ("tests" or "tests_hidden"), taken from the case's classname; `error` means
    the test couldn't run (a collection or fixture error) rather than failing an assertion."""
    if not xml_text or len(xml_text) > MAX_REPORT_BYTES:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for case in root.iter("testcase"):
        failure = next((c for c in case if c.tag in ("failure", "error")), None)
        skipped = any(c.tag == "skipped" for c in case)
        classname = case.get("classname") or ""
        out.append({"name": case.get("name") or "", "suite": classname.split(".")[0], "module": classname,
                    "passed": failure is None and not skipped, "skipped": skipped,
                    "error": failure is not None and failure.tag == "error",
                    "message": ((failure.get("message") or "") if failure is not None else "")[:500]})
    return out
