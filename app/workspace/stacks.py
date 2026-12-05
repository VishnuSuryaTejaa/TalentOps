"""What changes with a task's language (the manifest's stack.language), build item 19.

    python      pytest; the JUnit report comes from --junitxml; a test is a test_* function in a
                test_*.py or *_test.py file
    javascript  Node's built-in test runner or Vitest; the command names its report with {report}; a test
                is a test("…") or it("…") call in a *.test.js / *.spec.js file (or .mjs, .cjs, .jsx, .ts, .tsx)

A manifest command (run.test, run.start_check) is a list of words. In them:
    "python"    the box's interpreter
    {modules}   the folder holding the task's packages (a JavaScript task's node_modules, which sits beside
                the project, never inside it, so it's no part of the candidate's files)
    {report}    where the test run writes its JUnit report
    {tests}     the test folders and files to run; a folder becomes run.test_glob with {dir} filled in
                when the task has one (Node's test runner takes patterns, not folders)
A test command without {report} is pytest's: the report and the tests go at the end, as before.
"""
from __future__ import annotations

import ast
import re
from typing import Any

PYTHON, JAVASCRIPT = "python", "javascript"
JS_EXTENSIONS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")
_JS_TEST_FILE = re.compile(r"\.(?:test|spec)\.(?:js|jsx|mjs|cjs|ts|tsx)$")
# test("name", …) or it('name', …), with .only/.skip and the like; the name must be a plain string.
_JS_TEST = re.compile(r"""(?m)^[ \t]*(?:test|it)(?:\.(?:only|skip|todo|concurrent|fails))?[ \t]*\([ \t]*"""
                      r"""(['"`])((?:\\.|(?!\1)[^\\\n])*)\1""")
# Files a candidate could use to change how the tests run or what they report: grading uses the official
# copies, and drops ones the candidate added.
PROTECTED_NAMES = {
    PYTHON: ("conftest.py", "pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", "sitecustomize.py",
             "usercustomize.py"),
    JAVASCRIPT: ("package.json", "package-lock.json", ".npmrc", "vitest.config.js", "vitest.config.mjs",
                 "vitest.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.ts", "vitest.workspace.js",
                 "babel.config.js", ".babelrc", "jsconfig.json", "tsconfig.json", "node.config.json"),
}
ALL_PROTECTED = tuple(n for names in PROTECTED_NAMES.values() for n in names)


def language(stack: dict[str, Any] | None) -> str:
    return str((stack or {}).get("language") or PYTHON).lower()


_NAMES = {"python": "Python", "javascript": "JavaScript", "typescript": "TypeScript", "fastapi": "FastAPI",
          "express": "Express", "react": "React"}


def label(stack: dict[str, Any] | None) -> str:
    """How people read a task's stack: "Python · FastAPI", "JavaScript · React"."""
    parts = [language(stack), (stack or {}).get("framework")]
    return " · ".join(_NAMES.get(str(p).lower(), str(p)) for p in parts if p)


def is_test_file(path: str, lang: str | None = None) -> bool:
    """A test file by its name: pytest's test_*.py and *_test.py, or *.test.js and *.spec.js (and the other
    JavaScript extensions). With no language, either kind counts."""
    name = path.rsplit("/", 1)[-1]
    py = name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))
    js = bool(_JS_TEST_FILE.search(name))
    return py if lang == PYTHON else js if lang == JAVASCRIPT else py or js


def is_js(path: str) -> bool:
    return path.endswith(JS_EXTENSIONS)


def module_of(path: str, lang: str | None = None) -> str:
    """How a JUnit report names a test file: tests/test_orders.py → tests.test_orders (pytest); a
    JavaScript test file keeps its path (tests/orders.test.js)."""
    if lang == JAVASCRIPT or (lang is None and is_js(path)):
        return path
    return (path[:-3] if path.endswith(".py") else path).replace("/", ".")


def test_names(text: str, lang: str) -> set[str]:
    """The tests a file defines, read from its text without running it."""
    if lang == JAVASCRIPT:
        return {m.group(2) for m in _JS_TEST.finditer(text) if not (m.group(1) == "`" and "${" in m.group(2))}
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name.startswith("test")}


def case_name(name: str, lang: str) -> str:
    """A report's test name as the test file wrote it: pytest's parametrised cases (test_x[1]) count as
    test_x; Vitest names a test inside describe() "group > test"."""
    return name.rsplit(" > ", 1)[-1] if lang == JAVASCRIPT else name.split("[", 1)[0]


def candidate_copy(path: str, lang: str) -> str:
    """Where grading runs a candidate's changed copy of an official test file, under a name of its own:
    tests/test_orders.py → tests/test_orders__candidate.py, tests/orders.test.js → tests/orders__candidate.test.js."""
    m = _JS_TEST_FILE.search(path) if lang == JAVASCRIPT else None
    if m:
        return path[:m.start()] + "__candidate" + path[m.start():]
    return path[:-3] + "__candidate.py"


def original_of(path: str) -> str:
    """The official test file a candidate's copy (candidate_copy) was made from."""
    return path.replace("__candidate", "", 1)


def _is_folder(path: str) -> bool:
    return "." not in path.rsplit("/", 1)[-1]


def test_paths(tests: list[str], test_glob: str | None) -> list[str]:
    return [test_glob.replace("{dir}", t) if test_glob and _is_folder(t) else t for t in tests]


def template(cmd: list[str], *, python: str, modules: str) -> list[str]:
    """A test command with the interpreter and the packages' folder filled in, still holding {report} and
    {tests} (pytest's command gets them at the end)."""
    out = [python if c == "python" else c.replace("{modules}", modules) for c in cmd]
    if not any("{report}" in c for c in out):
        out += ["--junitxml={report}", "{tests}"]
    return out


def fill(tmpl: list[str], *, report: str, tests: list[str], test_glob: str | None = None) -> list[str]:
    """The command ready to run: {report} and {tests} filled in."""
    out: list[str] = []
    for c in tmpl:
        if c == "{tests}":
            out.extend(test_paths(tests, test_glob))
        else:
            out.append(c.replace("{report}", report))
    return out


def test_command(run: dict[str, Any], *, python: str, modules: str, report: str, tests: list[str]) -> list[str]:
    return fill(template(run["test"], python=python, modules=modules), report=report, tests=tests,
                test_glob=run.get("test_glob"))


def start_command(run: dict[str, Any], *, python: str, modules: str) -> list[str]:
    """The command that checks the app still starts (or builds)."""
    return [python if c == "python" else c.replace("{modules}", modules) for c in run["start_check"]]
