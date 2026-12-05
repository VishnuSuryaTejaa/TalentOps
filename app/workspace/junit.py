"""Test results from a JUnit XML report: pytest's (--junitxml), Node's test runner's (--test-reporter=junit)
and Vitest's (--reporter=junit). They name a test's file differently:

    pytest   classname="tests.test_orders"                 (a dotted module)
    Vitest   classname="tests/cart.test.jsx"               (the path from the project root)
    Node     classname="test" file="/abs/…/tests/x.test.js"  (an absolute path)
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from typing import Any

MAX_REPORT_BYTES = 2_000_000


def _relative(path: str, root: str | None) -> str:
    """A reported absolute path made relative to the project folder (also through a symlinked folder,
    such as macOS's /var → /private/var)."""
    if root:
        for r in dict.fromkeys((root.rstrip("/"), os.path.realpath(root).rstrip("/"))):
            if path.startswith(r + "/"):
                return path[len(r) + 1:]
    return path


# Vitest's failure types for a check of the behaviour: expect() and assert, and Testing Library's getBy…
# queries, which are checks that an element is on the page.
JS_CHECKS = ("AssertionError", "TestingLibraryElementError")


def _assertion(failure: ET.Element | None, message: str, js: bool) -> bool:
    """The test failed on a check of the behaviour (an assertion), not on an error such as a failed import."""
    if failure is None or failure.tag != "failure":
        return False
    if not js:
        return message.lower().startswith("assert")
    body = (failure.text or "")[:2000]        # Node: "cause: AssertionError [ERR_ASSERTION]: …"
    return (failure.get("type") or "").startswith(JS_CHECKS) or "ERR_ASSERTION" in body or "AssertionError" in body


def parse_junit(xml_text: str, root: str | None = None) -> list[dict[str, Any]]:
    """[{name, suite, module, passed, skipped, error, assertion, message}] for every test case. `module`
    names the test file (pytest's dotted module, or a JavaScript test file's path from the project folder
    `root`); `suite` is its top-level test folder ("tests" or "tests_hidden"). `error` means the test
    couldn't run (a collection or fixture error) rather than failing; `assertion` that it failed on a
    check of the behaviour."""
    if not xml_text or len(xml_text) > MAX_REPORT_BYTES:
        return []
    try:
        tree = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for case in tree.iter("testcase"):
        failure = next((c for c in case if c.tag in ("failure", "error")), None)
        skipped = any(c.tag == "skipped" for c in case)
        classname = case.get("classname") or ""
        file = case.get("file")
        js = bool(file) or "/" in classname
        module = _relative(file, root) if file else classname
        suite = module.split("/")[0] if js else module.split(".")[0]
        message = ((failure.get("message") or "") if failure is not None else "")[:500]
        out.append({"name": case.get("name") or "", "suite": suite, "module": module,
                    "passed": failure is None and not skipped, "skipped": skipped,
                    "error": failure is not None and failure.tag == "error",
                    "assertion": _assertion(failure, message, js), "message": message})
    return out
