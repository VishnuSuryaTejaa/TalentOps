"""Bug Forge (docs/INTERVIEW_V2_PLAN.md §7): new bugs for a coding task, generated, proved and ticketed.

    mutants()      mutations of the code's syntax tree (the operators below), each as exact text edits
    propose()      bugs an AI proposes, screened before they run (no imports, files, processes or network)
    trial()        each candidate runs the task's tests in a temporary folder (a run that times out is tried
                   again, fewer at a time, before it counts as a hang)
    judge()        a candidate is kept when the app starts, 1 to MAX_HIDDEN_FAILING hidden tests fail and at
                   most MAX_VISIBLE_FAILING visible ones, it isn't the same code as a bug the task already has,
                   and every feature can still be built on top of it
    estimate()     a first difficulty, until real solve rates exist (calibrate())
    write_ticket() an AI writes the customer-style ticket from what a customer would see (the failing checks,
                   never the bug, so it can't give the cause away), then the hiring team's notes from the bug
                   (the root cause and the Defend questions); a ticket that names a file, a function or a code
                   operator (leaks()), or that a second reading finds wrong (review_ticket(): claims the checks
                   don't show, a hint at the cause, a root cause the wrong way round), goes back to its writer
                   with what's wrong, up to three tries in all, then the bug is dropped
    calibrate()    real solve rates correct the difficulty, and outliers are retired
    reticket()     a forged bug's ticket written again, when a review of forge.json finds it wrong

Forged bugs live in app/tasks/<task>/forge.json, beside the hand-written ones in manifest.json; the
validator (scripts/validate_task.py) proves them, and the sets of bugs (ladders) interviews draw from.
scripts/bug_forge.py runs all of it.
"""
from __future__ import annotations

import ast
import bisect
import functools
import hashlib
import json
import logging
import re
from typing import Any

logger = logging.getLogger("talentops.forge")

MAX_HIDDEN_FAILING = 3          # a bug that breaks more is too broad for one ticket
MAX_VISIBLE_FAILING = 2
PER_FUNCTION = 3                # bugs per function (the task's own count), so a leaked "look in X" doesn't cover them all

# Operator → the category a ticket and the Defend planner see (the hand-written bugs use the same words).
CATEGORY = {
    "boundary": "off_by_one", "comparison": "wrong_comparison", "rounding_mode": "wrong_rounding",
    "dropped_statement": "missing_statement", "missing_guard": "missing_check", "negated_condition": "inverted_condition",
    "swapped_branches": "inverted_condition", "wrong_operator": "wrong_arithmetic", "dropped_term": "wrong_formula",
    "dropped_call": "missing_conversion", "swapped_arguments": "swapped_arguments", "constant": "wrong_constant",
    "missing_await": "missing_await", "naive_datetime": "timezone_naive", "proposed": "proposed",
}
# Which operators to prefer when two candidates are otherwise alike (realistic slips first).
PRIORITY = ["boundary", "dropped_term", "rounding_mode", "missing_guard", "dropped_statement", "swapped_branches",
            "comparison", "wrong_operator", "dropped_call", "constant", "negated_condition", "swapped_arguments",
            "missing_await", "naive_datetime", "proposed"]

_FLIP = {ast.Gt: (">", ">="), ast.GtE: (">=", ">"), ast.Lt: ("<", "<="), ast.LtE: ("<=", "<")}
_NEGATE = {ast.Eq: ("==", "!="), ast.NotEq: ("!=", "=="), ast.In: ("in", "not in"), ast.NotIn: ("not in", "in"),
           ast.Is: ("is", "is not"), ast.IsNot: ("is not", "is")}
_ARITH = {ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.Mult: ("*", "/"), ast.Div: ("/", "*")}
_ROUNDING = {"ROUND_HALF_UP": ["ROUND_HALF_EVEN", "ROUND_HALF_DOWN", "ROUND_DOWN"],
             "ROUND_HALF_EVEN": ["ROUND_HALF_UP", "ROUND_DOWN"], "ROUND_HALF_DOWN": ["ROUND_HALF_UP", "ROUND_DOWN"],
             "ROUND_DOWN": ["ROUND_HALF_UP", "ROUND_UP"], "ROUND_UP": ["ROUND_DOWN", "ROUND_HALF_UP"],
             "ROUND_CEILING": ["ROUND_FLOOR"], "ROUND_FLOOR": ["ROUND_CEILING"]}
_WRAPPERS = {"round", "int", "str", "float", "abs", "Decimal"}   # plus the code's own functions
_UPDATES = re.compile(r"invalidate|clear|evict|flush|refresh|reset|expire", re.I)


# ── generating ───────────────────────────────────────────────────────────────

class _Source:
    """One file: its text, syntax tree, parents and the character offset of every line."""

    def __init__(self, path: str, text: str) -> None:
        self.path, self.text = path, text
        self.lines = text.splitlines(keepends=True)
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line))
        self.tree = ast.parse(text)
        self.parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(self.tree):
            for child in ast.iter_child_nodes(node):
                self.parents[child] = node

    def offset(self, lineno: int, col: int) -> int:
        """ast columns count UTF-8 bytes; offsets here count characters."""
        line = self.lines[lineno - 1]
        return self.starts[lineno - 1] + len(line.encode("utf-8")[:col].decode("utf-8", errors="ignore"))

    def span(self, node: ast.AST) -> tuple[int, int]:
        return self.offset(node.lineno, node.col_offset), self.offset(node.end_lineno, node.end_col_offset)

    def src(self, node: ast.AST) -> str:
        a, b = self.span(node)
        return self.text[a:b]

    def function(self, node: ast.AST) -> str | None:
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return None

    def skipped(self, node: ast.AST) -> bool:
        """Decorators, type annotations and docstrings aren't mutated."""
        child = node
        while child in self.parents:
            parent = self.parents[child]
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child in parent.decorator_list:
                return True
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) and child is parent.returns:
                return True
            if isinstance(parent, ast.arg) and child is parent.annotation:
                return True
            if isinstance(parent, ast.AnnAssign) and child is parent.annotation:
                return True
            if isinstance(parent, (ast.Import, ast.ImportFrom)):
                return True
            child = parent
        return False

    def edit(self, start: int, end: int, new: str) -> dict[str, str] | None:
        """The change as an exact edit: whole lines, widened until the text to find occurs once."""
        a = bisect.bisect_right(self.starts, start) - 1
        b = bisect.bisect_right(self.starts, max(end - 1, start)) - 1
        while True:
            s, e = self.starts[a], self.starts[min(b + 1, len(self.lines))]
            find = self.text[s:e]
            if find and self.text.count(find) == 1:
                return {"file": self.path, "find": find, "replace": self.text[s:start] + new + self.text[end:e]}
            if a > 0:
                a -= 1
            elif b < len(self.lines) - 1:
                b += 1
            else:
                return None


def _op_span(src: _Source, left: ast.AST, right: ast.AST, token: str) -> tuple[int, int] | None:
    """Where the operator between two operands is (the gap can hold brackets and spaces too)."""
    a, b = src.span(left)[1], src.span(right)[0]
    gap = src.text[a:b]
    words = token.replace(" ", r"\s+")
    pattern = rf"(?<![\w]){words}(?![\w])" if token[0].isalpha() else rf"(?<![<>=!*/+\-]){re.escape(token)}(?![<>=*/])"
    found = list(re.finditer(pattern, gap))
    return (a + found[-1].start(), a + found[-1].end()) if len(found) == 1 else None


def _statement_lines(src: _Source, node: ast.stmt) -> tuple[int, int] | None:
    """The whole lines a statement sits on, when nothing else shares them (a trailing comment may)."""
    first, last = src.lines[node.lineno - 1], src.lines[node.end_lineno - 1]
    before = first.encode("utf-8")[:node.col_offset].decode("utf-8", errors="ignore")
    after = last.encode("utf-8")[node.end_col_offset:].decode("utf-8", errors="ignore").strip()
    if before.strip() or (after and not after.startswith("#")):
        return None
    return src.starts[node.lineno - 1], src.starts[node.end_lineno]


def _delete(src: _Source, node: ast.stmt) -> tuple[int, int, str] | None:
    """Delete a statement; a block it leaves empty gets `pass`."""
    where = _statement_lines(src, node)
    if where is None:
        return None
    parent = src.parents.get(node)
    body = next((getattr(parent, f) for f in ("body", "orelse", "finalbody") if node in (getattr(parent, f, None) or [])), [])
    rest = [s for s in body if s is not node and not _is_docstring(src, s)]
    indent = src.lines[node.lineno - 1][:len(src.lines[node.lineno - 1]) - len(src.lines[node.lineno - 1].lstrip())]
    return where[0], where[1], ("" if rest else f"{indent}pass\n")


def _is_docstring(src: _Source, node: ast.AST) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _strip_parens(src: _Source, start: int, end: int) -> tuple[int, int]:
    """(a) → a, when the brackets are only grouping (not a call's or a subscript's)."""
    if start > 0 and end < len(src.text) and src.text[start - 1] == "(" and src.text[end] == ")":
        before = src.text[:start - 1].rstrip()
        if not before or not (before[-1].isalnum() or before[-1] in "_)]"):
            return start - 1, end + 1
    return start, end


def mutants(files: dict[str, str], package: str | None = None) -> list[dict[str, Any]]:
    """Every mutation of the project's code (not its tests) as a candidate bug:
    {id, operator, category, file, line, function, description, edits}. Most break nothing or break too
    much; trial() and judge() keep the ones that make a good ticket."""
    out: list[dict[str, Any]] = []
    own = {n.name for path, text in files.items() if _is_code(path, package)
           for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for path in sorted(files):
        if not _is_code(path, package):
            continue
        src = _Source(path, files[path])
        for node in ast.walk(src.tree):
            if isinstance(node, ast.AST) and hasattr(node, "lineno") and not src.skipped(node):
                for operator, start, end, new, note in _mutations(src, node, own):
                    _add(out, src, node, operator, start, end, new, note)
        out.extend(_rounding_mutants(src))
    seen, unique = set(), []
    for m in out:                                       # the same edit reached from two nodes counts once
        key = json.dumps(m["edits"], sort_keys=True)
        if key not in seen:
            seen.add(key)
            unique.append(m)
    return unique


def _is_code(path: str, package: str | None) -> bool:
    if not path.endswith(".py") or path.rsplit("/", 1)[-1].startswith("test") or path.startswith(("tests", "test")):
        return False
    return package is None or path.startswith(package.rstrip("/") + "/")


def _mutations(src: _Source, node: ast.AST, own: set[str]):
    """(operator, start, end, new text, note) for each mutation of one node."""
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        op = type(node.ops[0])
        table, operator = (_FLIP, "boundary") if op in _FLIP else (_NEGATE, "comparison") if op in _NEGATE else (None, "")
        if table:
            old, new = table[op]
            where = _op_span(src, node.left, node.comparators[0], old)
            if where:
                yield operator, where[0], where[1], new, f"{old} → {new}"
    elif isinstance(node, ast.BinOp) and type(node.op) in _ARITH and not _constant_only(node):
        old, new = _ARITH[type(node.op)]
        where = _op_span(src, node.left, node.right, old)
        if where:
            yield "wrong_operator", where[0], where[1], new, f"{old} → {new}"
        if isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
            start, end = _strip_parens(src, *src.span(node))
            yield "dropped_term", start, end, src.src(node.left), f"drops “{old} {src.src(node.right)}”"
    elif isinstance(node, ast.IfExp):
        a, b = src.span(node)
        yield ("swapped_branches", a, b, f"{src.src(node.orelse)} if {src.src(node.test)} else {src.src(node.body)}",
               "swaps the two outcomes")
        if not isinstance(node.test, (ast.Compare, ast.BoolOp)):
            ta, tb = src.span(node.test)
            yield "negated_condition", ta, tb, f"not {src.src(node.test)}", "negates the condition"
    elif isinstance(node, ast.If) and not isinstance(node.test, (ast.Compare, ast.BoolOp)):
        ta, tb = src.span(node.test)
        yield "negated_condition", ta, tb, f"not {src.src(node.test)}", "negates the condition"
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        if node.args and not isinstance(node.args[0], ast.Starred) and (name in _WRAPPERS or name in own) \
                and not isinstance(src.parents.get(node), ast.Expr):
            a, b = src.span(node)
            yield "dropped_call", a, b, src.src(node.args[0]), f"drops the call to {name}()"
        if name in own and len(node.args) >= 2 and not any(isinstance(x, ast.Starred) for x in node.args[:2]):
            (a0, b0), (a1, b1) = src.span(node.args[0]), src.span(node.args[1])
            text = src.text
            yield ("swapped_arguments", a0, b1, text[a1:b1] + text[b0:a1] + text[a0:b0],
                   f"swaps the first two arguments of {name}()")
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "now" and node.args:
        a, b = src.span(node)
        yield "naive_datetime", a, b, f"{src.src(node.func)}()", "drops the time zone"
    elif isinstance(node, ast.Await):
        a, b = src.span(node)
        yield "missing_await", a, b, src.src(node.value), "drops the await"
    elif isinstance(node, ast.Constant) and type(node.value) is int:
        a, b = src.span(node)
        for value in (node.value + 1, node.value - 1):
            if value >= 0:
                yield "constant", a, b, str(value), f"{node.value} → {value}"
    if isinstance(node, ast.stmt) and src.function(node) and not _is_docstring(src, node):
        if _droppable(node):
            gone = _delete(src, node)
            if gone:
                target = node.value.func if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) else None
                name = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else ""
                yield "dropped_statement", gone[0], gone[1], gone[2], f"deletes “{src.src(node).splitlines()[0].strip()}”" \
                    + (" (stale data)" if _UPDATES.search(name or "") else "")
        elif isinstance(node, ast.If) and not node.orelse and isinstance(node.body[-1], (ast.Raise, ast.Return)) \
                and len(node.body) <= 2:
            gone = _delete(src, node)
            if gone:
                yield "missing_guard", gone[0], gone[1], gone[2], f"deletes the check “if {src.src(node.test)}”"


def _constant_only(node: ast.BinOp) -> bool:
    return all(isinstance(x, ast.Constant) for x in (node.left, node.right))


def _droppable(node: ast.stmt) -> bool:
    """Statements whose absence is a plausible slip: calls made for their effect, and updates to state."""
    if isinstance(node, ast.Expr):
        return isinstance(node.value, (ast.Call, ast.Await))
    if isinstance(node, ast.AugAssign):
        return True
    if isinstance(node, ast.Assign):
        return all(isinstance(t, (ast.Subscript, ast.Attribute)) for t in node.targets)
    return False


def _rounding_mutants(src: _Source) -> list[dict[str, Any]]:
    """A rounding mode swapped for another (ROUND_HALF_UP → ROUND_HALF_EVEN), with the import it needs."""
    out: list[dict[str, Any]] = []
    imports = {a.asname or a.name: n for n in src.tree.body if isinstance(n, ast.ImportFrom) and n.module == "decimal"
               for a in n.names}
    uses = [n for n in ast.walk(src.tree) if isinstance(n, ast.Name) and n.id in _ROUNDING and not src.skipped(n)]
    for node in uses:
        imp = imports.get(node.id)
        start, end = src.span(node)
        for new in _ROUNDING[node.id]:
            note = f"{node.id} → {new}"
            if new in imports:                          # already imported: only the use changes
                e = src.edit(start, end, new)
                m = _candidate(src, node, "rounding_mode", note, [e]) if e else None
            elif imp is not None and src.starts[imp.end_lineno] <= start:
                a, b = src.starts[imp.lineno - 1], src.starts[imp.end_lineno]
                old_line = src.text[a:b]
                alone = sum(1 for n in uses if n.id == node.id) == 1     # then the old name leaves the import
                kept = sorted({*(x.name for x in imp.names if not (alone and x.name == node.id)), new},
                              key=lambda n: (n.upper() != n, n))           # constants first, as isort does
                new_line = re.sub(r"import\s+.*", "import " + ", ".join(kept), old_line.rstrip("\n")) + "\n"
                moved = _Source(src.path, src.text[:a] + new_line + src.text[b:])
                shift = len(new_line) - len(old_line)
                second = moved.edit(start + shift, end + shift, new)
                m = _candidate(src, node, "rounding_mode", note,
                               [{"file": src.path, "find": old_line, "replace": new_line}, second]) if second else None
            else:
                m = None
            if m:
                out.append(m)
    return out


def _add(out: list[dict[str, Any]], src: _Source, node: ast.AST, operator: str, start: int, end: int, new: str,
         note: str) -> None:
    e = src.edit(start, end, new)
    if e is None or e["find"] == e["replace"]:
        return
    m = _candidate(src, node, operator, note, [e])
    if m:
        out.append(m)


def _candidate(src: _Source, node: ast.AST, operator: str, note: str, edits: list[dict[str, str]]) -> dict[str, Any] | None:
    text = src.text
    for e in edits:
        if text.count(e["find"]) != 1:
            return None
        text = text.replace(e["find"], e["replace"])
    try:
        ast.parse(text)
    except SyntaxError:
        return None
    function = src.function(node)
    where = f"{src.path}:{node.lineno}" + (f" in {function}()" if function else "")
    stem = src.path.rsplit("/", 1)[-1].removesuffix(".py")
    digest = hashlib.sha256(json.dumps(edits, sort_keys=True).encode()).hexdigest()[:6]
    return {"id": f"forge-{stem}-{operator.replace('_', '-')}-{digest}", "operator": operator,
            "category": CATEGORY.get(operator, operator), "file": src.path, "line": node.lineno, "function": function,
            "description": f"{where}: {note}", "edits": edits}


# ── trying them ──────────────────────────────────────────────────────────────

def trial(task_id: str, candidates: list[dict[str, Any]], *, runner=None, workers: int | None = None,
          timeout_s: int = 45) -> dict[str, dict[str, Any]]:
    # A bug that breaks nearly every test makes pytest slow (a long traceback per test): with several runs
    # side by side that can take 20 s, so the limit leaves room before a run counts as hanging.
    """Run each candidate on its own (start check, visible and hidden tests) and, for the ones that look
    usable, with every feature's reference built on top (acceptance tests too).
    Returns {id: {started, timed_out, hidden, visible, messages, feature_issues}}."""
    from app.workspace import tasks, validation
    m = tasks.manifest(task_id)
    run = validation.run_spec(task_id, timeout_s=min(int(m["run"].get("timeout_s", 60)), timeout_s))
    repo = tasks.repo_files(task_id)
    suite = {**tasks.visible_tests(task_id), **tasks.hidden_tests(task_id)}
    acceptance = tasks.acceptance_tests(task_id)
    dirs = [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR]
    runner, workers = runner or validation.run_local, workers or validation.WORKERS
    obs: dict[str, dict[str, Any]] = {}
    jobs = {}
    for c in candidates:
        try:
            jobs[c["id"]] = ({**tasks.apply_bugs(repo, [c]), **suite}, dirs)
        except tasks.TaskError as exc:
            obs[c["id"]] = {"started": False, "timed_out": False, "hidden": [], "visible": [], "messages": {},
                            "feature_issues": [], "error": str(exc)}
    for cid, r in _patient(jobs, run, runner, workers).items():
        failing = {n for n, ok in r["tests"].items() if not ok}
        obs[cid] = {"started": r["started"], "timed_out": bool(r.get("timed_out")),
                    "hidden": sorted(n for n in failing if r["where"].get(n) == tasks.HIDDEN_DIR),
                    "visible": sorted(n for n in failing if r["where"].get(n) == tasks.VISIBLE_DIR),
                    "messages": {n: (r.get("messages") or {}).get(n, "") for n in failing}, "feature_issues": []}
    jobs = {}
    for c in candidates:
        if basic_reason(obs[c["id"]]):
            continue
        for f in m.get("features") or []:
            ref = {"id": f"{f['id']} (reference)", "edits": f["reference"]}
            try:
                tasks.apply_bugs(tasks.apply_bugs(repo, [c]), [ref])        # built on the code with the bug in it
                jobs[f"{c['id']}|{f['id']}"] = ({**tasks.apply_bugs(repo, [ref, c]), **suite, **acceptance},
                                                [*dirs, tasks.ACCEPTANCE_DIR])
            except tasks.TaskError:
                obs[c["id"]]["feature_issues"].append(f"the {f['id']} feature can't be built with it in the code")
    features = {f["id"]: f for f in m.get("features") or []}
    for key, r in _patient(jobs, run, runner, workers).items():
        cid, fid = key.split("|", 1)
        o, f = obs[cid], features[fid]
        hidden = {n for n, ok in r["tests"].items() if not ok and r["where"].get(n) == tasks.HIDDEN_DIR}
        broken = {n for n, ok in r["tests"].items() if not ok and r["where"].get(n) == tasks.ACCEPTANCE_DIR}
        if not r["started"] or hidden != set(o["hidden"]):
            o["feature_issues"].append(f"with the {fid} feature built, it breaks other hidden tests")
        if broken & set(f["acceptance_tests"]):
            o["feature_issues"].append(f"with it in the code, the {fid} feature can't pass its checks")
    return obs


def _patient(jobs: dict[str, Any], run: dict[str, Any], runner, workers: int) -> dict[str, dict[str, Any]]:
    """validation.run_many, with the runs that timed out tried again, half as many at a time: a busy
    machine can time a run out, so only a run that times out twice counts as a hang."""
    from app.workspace import validation
    results = validation.run_many(jobs, run, runner, workers)
    slow = {key: jobs[key] for key, r in results.items() if r.get("timed_out")}
    if slow:
        results.update(validation.run_many(slow, run, runner, max(1, workers // 2)))
    return results


def basic_reason(o: dict[str, Any]) -> str | None:
    """Why a candidate can't be a ticket on its own results, or None."""
    if o.get("error"):
        return "it doesn't apply"
    if o.get("timed_out"):
        return "the tests hang"
    if not o.get("started"):
        return "the app doesn't start"
    if not o.get("hidden"):
        return "no hidden test fails"
    if len(o["hidden"]) > MAX_HIDDEN_FAILING:
        return f"too broad: {len(o['hidden'])} hidden tests fail"
    if len(o.get("visible") or []) > MAX_VISIBLE_FAILING:
        return f"too broad: {len(o['visible'])} visible tests fail"
    return None


def _changed_lines(files: dict[str, str], edits: list[dict[str, str]]) -> set[tuple[str, int]]:
    """The lines of the original files an edit really changes (not the context around it)."""
    out: set[tuple[str, int]] = set()
    for e in edits:
        text = files.get(e["file"], "")
        at = text.find(e["find"])
        if at < 0:
            continue
        first = text.count("\n", 0, at) + 1
        old, new = e["find"].splitlines(), e["replace"].splitlines()
        head = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
        tail = 0
        while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
            tail += 1
        span = range(head, max(head + 1, len(old) - tail))
        out.update((e["file"], first + i) for i in span)
    return out


def _function_at(text: str, lineno: int) -> str | None:
    best = None
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= lineno <= node.end_lineno:
            if best is None or node.lineno > best.lineno:
                best = node
    return best.name if best else None


def _places(files: dict[str, str], edits: list[dict[str, str]]) -> tuple[set[tuple[str, int]], set[tuple[str, str]]]:
    lines = _changed_lines(files, edits)
    functions = {(f, name) for f, n in lines if (name := _function_at(files[f], n))}
    return lines, functions


def _code_key(files: dict[str, str], bug: dict[str, Any]) -> str | None:
    from app.workspace import tasks
    try:
        after = tasks.apply_bugs(files, [bug])
    except tasks.TaskError:
        return None
    changed = sorted((p, t) for p, t in after.items() if files.get(p) != t)
    return hashlib.sha256(json.dumps(changed).encode()).hexdigest()


def judge(task_id: str, candidates: list[dict[str, Any]], obs: dict[str, dict[str, Any]],
          limit: int = 16) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Which candidates become bugs: those that pass basic_reason() and the feature checks, aren't the same
    code as a bug the task has, and don't sit on a line another bug changes; at most PER_FUNCTION bugs per
    function (counting the task's own), narrowest symptoms and most realistic slips first, up to `limit`.
    Returns (kept, [{id, description, reason}] for the rest)."""
    from app.workspace import tasks
    repo = tasks.repo_files(task_id)
    existing = tasks.manifest(task_id)["bugs"]
    same_code = {k: b["id"] for b in existing if (k := _code_key(repo, b))}
    taken: set[tuple[str, int]] = set()
    per_function: dict[tuple[str, str], int] = {}
    for b in existing:
        lines, functions = _places(repo, b["edits"])
        taken |= lines
        for fn in functions:
            per_function[fn] = per_function.get(fn, 0) + 1
    rejected, usable = [], []
    for c in candidates:
        o = obs.get(c["id"]) or {"error": "not run"}
        reason = basic_reason(o) or next(iter(o.get("feature_issues") or []), None)
        if reason is None and _code_key(repo, c) in same_code:
            reason = f"the same code as {same_code[_code_key(repo, c)]}"
        if reason:
            rejected.append({"id": c["id"], "description": c["description"], "reason": reason})
        else:
            usable.append(c)
    usable.sort(key=lambda c: (len(obs[c["id"]]["hidden"]) + len(obs[c["id"]]["visible"]),
                               PRIORITY.index(c["operator"]) if c["operator"] in PRIORITY else len(PRIORITY), c["id"]))
    kept = []
    for c in usable:
        lines, functions = _places(repo, c["edits"])
        if lines & taken:
            reason = "it changes a line another bug changes"
        elif any(per_function.get(fn, 0) >= PER_FUNCTION for fn in functions):
            reason = f"{PER_FUNCTION} bugs already sit in {', '.join(sorted(f'{n}()' for _, n in functions))}"
        elif len(kept) >= limit:
            reason = f"over the limit of {limit} new bugs"
        else:
            kept.append(c)
            taken |= lines
            for fn in functions:
                per_function[fn] = per_function.get(fn, 0) + 1
            continue
        rejected.append({"id": c["id"], "description": c["description"], "reason": reason})
    return kept, rejected


# ── tickets ──────────────────────────────────────────────────────────────────

TICKET_SYSTEM = """You write the ticket for a problem in a small codebase, for a debugging exercise used in job \
interviews. The candidate gets your ticket and the codebase, and has to find and fix the cause on their own. You \
aren't told the cause, and you mustn't guess it: report what the customer saw.

Write it the way a customer, a support agent or a finance colleague would report the problem: what they did, \
what they expected and what they saw instead, with one concrete example (amounts, currency, what happened to the \
order) taken from the failing checks below. Two to four sentences. Amounts in INR use ₹, JPY ¥, USD $ and EUR €, \
in the currency the checks use (their helpers show the default); the API's paths (like GET /orders/{id}) may be \
named, as a support agent would. Before writing, work out every order in the checks with the rules in the \
project's README: its subtotal, discount, tax and total. Take amounts from the checks as they are, and check \
your arithmetic. The amounts must make sense to a reader who knows nothing else: give the order's total when a \
refund is measured against it, rather than leave two numbers that don't seem to match. A refund is "full" only \
when it equals the order's total, discount and tax included.

Report only what the "It fails" lines show going wrong. A check stops at its first failed assert, so the lines \
after it never ran: never claim that they go wrong too. Report what happened in those examples, and don't turn \
them into a rule about which inputs fail (like "any amount with paise is refused"): working that out is the \
candidate's job. When a check fails with a Python error rather than a \
wrong value, the app crashed: the customer saw a server error (HTTP 500), never the error's name. When a \
response carries a message saying what's wrong (a validation error, say), give its status code but not its \
wording: the candidate should find that by reproducing the request.

Never name or hint at a file, function, class, variable, constant, module, code operator (like >= or +=) or \
line. Never guess at the cause, where to look or how to fix it, and never mention tests, code, caching, \
exceptions, error types (like TypeError) or rounding modes.

ticket_title is the customer's subject line, naming the symptom ("Refunds don't show on the order").

Return JSON: {"ticket_title": "...", "ticket_body": "..."}"""

NOTES_SYSTEM = """You write the hiring team's notes on one bug in a debugging exercise used in job interviews. You \
get the bug (the original code and the code with the bug in it), the checks that fail with it, and the ticket \
the candidate gets. The candidate never sees your notes.
- title: 2 to 5 words naming the cause, like "Discount boundary" or "Stale cache after refund";
- root_cause: one or two sentences on the code as it is now, with the bug in it (the "became" version): where \
the bug is, what it does wrong, and what the original code did instead. Get the direction right: read the \
before and after lines carefully;
- probes: two questions to ask the candidate afterwards: how they tracked it down, and how they made sure the \
fix is right and didn't break anything else.

Return JSON: {"title": "...", "root_cause": "...", "probes": ["...", "..."]}"""

_CODE_TOKENS = re.compile(r">=|<=|==|!=|\+=|-=|`|\b\w+\(\)|\b[a-z_]+\.[a-z_]+\(")
_ERROR_NAMES = re.compile(r"\b[A-Z][A-Za-z]*(?:Error|Exception)\b")     # TypeError, KeyError: not "server error"
_GIVEAWAYS = re.compile(
    r"\b(cach\w*|invalidat\w*|rounding mode|half[ -](up|even|down)|banker\w*|off[ -]by[ -]one|operators?|"
    r"variables?|functions?|methods?|modules?|source code|the code|codebase|line \d+|tests?|test suite|"
    r"stack ?traces?|exceptions?|imports?|quantiz\w*|decimal module|if[ -]statements?|comparisons?)\b", re.I)


def identifiers(files: dict[str, str]) -> set[str]:
    """Names in the code that only a programmer would write (snake_case, CamelCase, CONSTANTS), and file names."""
    out: set[str] = set()
    for path, text in files.items():
        out.add(path.rsplit("/", 1)[-1])
        if not path.endswith(".py"):
            continue
        for node in ast.walk(ast.parse(text)):
            name = (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
                    else node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    else node.arg if isinstance(node, ast.arg) else None)
            if name and ("_" in name.strip("_") or re.search(r"[a-z][A-Z]", name) or (name.isupper() and len(name) > 3)):
                out.add(name)
    return out


def leaks(text: str, files: dict[str, str]) -> list[str]:
    """What in a ticket gives the bug away: code names, file names, code operators, error types and words
    like "cache"."""
    found = {name for name in identifiers(files) if re.search(rf"(?<![\w.]){re.escape(name)}(?![\w])", text)}
    found |= {m.group(0) for m in _CODE_TOKENS.finditer(text)}
    found |= {m.group(0) for m in _ERROR_NAMES.finditer(text)}
    found |= {m.group(0).lower() for m in _GIVEAWAYS.finditer(text)}
    if re.search(r"\b[\w/]+\.py\b", text):
        found.add("a file name")
    return sorted(found)


def _test_source(tests: dict[str, str], name: str) -> str:
    for text in tests.values():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                return ast.get_source_segment(text, node) or ""
    return ""


def _helpers(tests: dict[str, str], sources: list[str]) -> list[str]:
    """The test files' own helper functions (not tests) that the given checks call, like make_order()."""
    out: list[str] = []
    for text in tests.values():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test") \
                    and any(re.search(rf"\b{re.escape(node.name)}\(", s) for s in sources):
                segment = ast.get_source_segment(text, node)
                if segment and segment not in out:
                    out.append(segment)
    return out


def _what_failed(message: str) -> str:
    """A failure message without the text its assert carried (`assert r.status_code == 201, r.text` adds the
    response body): an error body often says what's wrong ("no more than 1 decimal place"), which the ticket
    must leave to the candidate. The assert itself, with the status code, stays."""
    lines = message.splitlines()
    if not lines or not lines[0].startswith("AssertionError: ") or lines[0].startswith("AssertionError: assert "):
        return message
    start = next((i for i, line in enumerate(lines[1:], 1) if line.startswith("assert ")), None)
    return message if start is None else "AssertionError: " + "\n".join(lines[start:])


def evidence(task_id: str, candidate: dict[str, Any] | None, o: dict[str, Any]) -> str:
    """What goes wrong with a bug: the failing checks, each with the assert it stops at, the helpers they call,
    and the project's README (its rules: tax, discounts, rounding); with the bug itself (its edits, before and
    after) unless candidate is None. The ticket writer sees it without the bug; the notes writer and the
    reviewer, with it."""
    from app.workspace import tasks
    tests = {**tasks.visible_tests(task_id), **tasks.hidden_tests(task_id)}
    readme = (tasks.repo_files(task_id).get("README.md") or "").strip()[:3000]
    parts = [f"THE PROJECT'S README (the candidate has it too):\n{readme}\n"] if readme else []
    if candidate is not None:
        parts += ["THE BUG (for you only; the candidate must never learn any of this):", candidate["description"]]
        for e in candidate["edits"]:
            parts += [f"In {e['file']}, this (the original, correct code):", e["find"].rstrip("\n") or "(nothing)",
                      "became (the code with the bug in it):", e["replace"].rstrip("\n") or "(deleted)"]
        parts.append("")
    parts += ["WHAT GOES WRONG: checks that fail" + (" with the bug in the code" if candidate is not None else "")
              + ". Each stops at the assert its \"It fails\" line shows; the lines after that never ran."]

    def failing(names: list[str]) -> None:
        for name in names:
            parts.extend([_test_source(tests, name), f"It fails: {_what_failed(o['messages'].get(name) or 'assertion failed')}", ""])
    failing(o["hidden"])
    if o["visible"]:
        parts.append("The candidate's own visible tests show it too:")
        failing(o["visible"])
    else:
        parts.append("The candidate's visible tests all still pass, so the ticket is all they have to go on.")
    helpers = _helpers(tests, [_test_source(tests, n) for n in [*o["hidden"], *o["visible"]]])
    if helpers:
        parts += ["", "HELPERS THESE CHECKS CALL:", *helpers]
    return "\n".join(parts)


def ticket_prompt(task_id: str, o: dict[str, Any]) -> str:
    """What the ticket writer sees: what a customer would (the failing checks), never the bug."""
    from app.workspace import tasks
    parts = [evidence(task_id, None, o)]
    examples = [b for b in tasks.manifest(task_id)["bugs"] if b.get("source") != "forge"][:2]
    if examples:
        parts += ["", "TICKETS ALREADY WRITTEN FOR THIS CODEBASE (for the tone only; don't reuse them):"]
        parts += [f"- {b['ticket']['title']}: {b['ticket']['body']}" for b in examples]
    return "\n".join(parts)


def notes_prompt(task_id: str, candidate: dict[str, Any], o: dict[str, Any], ticket: dict[str, Any]) -> str:
    return "\n".join([evidence(task_id, candidate, o), "", "THE TICKET THE CANDIDATE GETS:",
                      f"{ticket['ticket_title']}: {ticket['ticket_body']}"])


REVIEW_SYSTEM = """You check a ticket written for one bug in a debugging exercise used in job interviews, before \
any candidate sees it. You get the bug (the original code and the code with the bug in it), the checks that \
fail with it, and what was written: the ticket, by someone who wasn't told the cause, and the root cause for \
the hiring team. Check each of these, and be strict:
1. Every problem the ticket reports is shown by an "It fails" line. A check stops at its first failed assert, \
so a ticket that claims a later line of the same check goes wrong too is wrong.
2. Every amount and currency in the ticket is right. First work out every order in the checks yourself, with \
the README's rules: its subtotal, discount, tax and total (the helpers show the default currency). Then \
recompute each amount in the ticket, and check each word about an amount, like "full", "exactly", "the total" \
or "the rest": a refund is full only when it equals the order's total, discount and tax included. One wrong \
number or word is a problem.
3. The ticket's example is clear: its amounts and steps make sense to a reader who knows nothing else.
4. Read the title and the body as the candidate would. Neither points at the cause, the place in the code or \
the fix, or turns the examples into a rule about which inputs fail (the title names the symptom). Neither \
names an error type (a crash is a server error to a customer) or passes on the wording of an error message \
that says what's wrong (its status code is enough).
5. root_cause describes the code with the bug in it correctly, the right way round (what it does now, and \
what the original did), and names the right place.
Return JSON: {"ok": true or false, "problems": [...], "root_cause_ok": true or false, "root_cause_problems": \
[...]}. ok and problems cover points 1 to 4 (the ticket), root_cause_ok and root_cause_problems point 5; each \
problem is one short sentence saying what to change."""


def review_prompt(task_id: str, candidate: dict[str, Any], o: dict[str, Any], fields: dict[str, Any]) -> str:
    return "\n".join([evidence(task_id, candidate, o), "", "WHAT WAS WRITTEN:",
                      f"Ticket title: {fields['ticket_title']}", f"Ticket body: {fields['ticket_body']}",
                      f"root_cause (for the hiring team only): {fields['root_cause']}"])


async def review_ticket(task_id: str, candidate: dict[str, Any], o: dict[str, Any], fields: dict[str, Any], *,
                        chat=None, model: str | None = None) -> tuple[list[str], list[str]]:
    """What a second reading finds wrong with a ticket, and with its root cause: ([], []) when both are fine.
    Raises if the model can't be reached, so an unchecked ticket is never kept."""
    messages = [{"role": "system", "content": REVIEW_SYSTEM},
                {"role": "user", "content": review_prompt(task_id, candidate, o, fields)}]
    data = _parse(await (chat or _chat)(messages, model, 0.0))
    if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
        return ["the review didn't give a verdict"], []

    def verdict(ok: str, listed: str) -> list[str]:
        if not isinstance(data.get(ok), bool):
            return ["the review didn't give a verdict on it"]
        problems = [str(p).strip() for p in data.get(listed) or [] if str(p).strip()][:5]
        return [] if data[ok] else (problems or ["the reviewer rejected it without saying why"])
    return verdict("ok", "problems"), verdict("root_cause_ok", "root_cause_problems")


def _ticket_fields(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    out = {k: str(data.get(k) or "").strip() for k in ("ticket_title", "ticket_body")}
    return out if 8 <= len(out["ticket_title"]) <= 100 and 60 <= len(out["ticket_body"]) <= 900 else None


def _note_fields(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    out = {k: str(data.get(k) or "").strip() for k in ("title", "root_cause")}
    probes = [str(p).strip() for p in data.get("probes") or [] if str(p).strip()][:2]
    ok = 3 <= len(out["title"]) <= 60 and 15 <= len(out["root_cause"]) <= 500 and len(probes) == 2
    return {**out, "probes": probes} if ok else None


def _parse(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        found = re.search(r"\{.*\}", raw or "", re.S)
        try:
            return json.loads(found.group(0)) if found else None
        except ValueError:
            return None


RATE_LIMIT_TRIES = 10    # a batch job can wait out the free tier's per-minute limits


async def _chat(messages: list[dict[str, str]], model: str | None = None, temperature: float = 0.4,
                reasoning: str | None = None) -> str:
    import asyncio
    from app.config import settings
    from app.services.llm_clients import _retry_after, groq_chat
    model = model or settings.FORGE_MODEL
    extra = {"reasoning_effort": reasoning or settings.FORGE_REASONING} if "gpt-oss" in model else {}
    for attempt in range(RATE_LIMIT_TRIES):
        try:
            return await groq_chat(messages, json_mode=True, max_tokens=4000, temperature=temperature, model=model,
                                   **extra)
        except Exception as exc:
            wait = _retry_after(exc)
            if wait is None or attempt == RATE_LIMIT_TRIES - 1:
                raise
            logger.info("Bug Forge: the model's rate limit; waiting %.0fs.", wait + 1)
            await asyncio.sleep(min(wait, 60) + 1)
    raise RuntimeError("unreachable")


TICKET_TRIES = 3


async def write_ticket(task_id: str, candidate: dict[str, Any], o: dict[str, Any], *, chat=None,
                       model: str | None = None) -> tuple[dict[str, Any] | None, str]:
    """The ticket and the hiring team's notes for one bug: (fields, "") or (None, why there's none). The
    ticket is written from what a customer would see, without the bug, so it can't give the cause away; the
    notes (title, root cause, Defend questions), from the bug. A ticket that names code (leaks()) or that a
    second reading finds wrong (review_ticket()) goes back to its writer with what's wrong, and so do notes
    with a wrong root cause, for up to TICKET_TRIES rounds; then the bug is dropped."""
    from app.workspace import tasks
    ask = chat or _chat
    files = {**tasks.repo_files(task_id), **tasks.visible_tests(task_id)}
    writer = [{"role": "system", "content": TICKET_SYSTEM}, {"role": "user", "content": ticket_prompt(task_id, o)}]
    noter: list[dict[str, str]] = []
    ticket: dict[str, Any] | None = None
    notes: dict[str, Any] | None = None
    raw = raw_notes = problem = ""

    def back(conversation: list[dict[str, str]], said: str, what: str) -> None:
        conversation += [{"role": "assistant", "content": said or ""},
                         {"role": "user", "content": f"That can't be used: {what.rstrip('.')}. Write it again, "
                                                     "following every rule."}]
    for _ in range(TICKET_TRIES):
        try:
            if ticket is None:
                raw = await ask(writer, model)
                ticket = _ticket_fields(_parse(raw))
                if ticket is None:
                    problem = "didn't have every field, at the length asked for"
                elif found := leaks(f"{ticket['ticket_title']}\n{ticket['ticket_body']}", files):
                    problem, ticket = "gave the bug away (" + ", ".join(found) + ")", None
                if ticket is None:
                    back(writer, raw, f"it {problem}")
                    continue
            if notes is None:
                noter = noter or [{"role": "system", "content": NOTES_SYSTEM},
                                  {"role": "user", "content": notes_prompt(task_id, candidate, o, ticket)}]
                raw_notes = await ask(noter, model)
                notes = _note_fields(_parse(raw_notes))
                if notes is None:
                    problem = "came without every note, at the length asked for"
                    back(noter, raw_notes, "it didn't have every field, at the length asked for")
                    continue
            on_ticket, on_cause = await review_ticket(task_id, candidate, o, {**ticket, **notes}, chat=chat,
                                                      model=model)
        except Exception as exc:          # the provider: go on to the next bug rather than stop the run
            return None, f"the model couldn't be reached ({str(exc)[:120]})"
        if not on_ticket and not on_cause:
            return {**ticket, **notes}, ""
        problem = "was found wrong on a second reading: " + " ".join([*on_ticket, *on_cause])
        if on_ticket:
            back(writer, raw, "it was found wrong on a second reading: " + " ".join(on_ticket))
            ticket = None
        if on_cause:
            back(noter, raw_notes, "the root cause was found wrong on a second reading: " + " ".join(on_cause))
            notes = None
    return None, f"the ticket {problem}"


# ── bugs an AI proposes ──────────────────────────────────────────────────────

PROPOSE_SYSTEM = """You plant realistic bugs in a small codebase for a debugging exercise in job interviews. Each \
bug is a slip developers really make: an off-by-one, a wrong comparison, a missing await, swapped arguments, a \
stale cache, a timezone-naive date, a query in a loop, a missing check, a wrong status. It must change what the \
HTTP API returns in one specific situation, without crashing the app or breaking everything.

Each bug is a list of exact edits: "find" is text copied exactly from one file (it must occur exactly once in \
that file; copy whole lines), and "replace" is what it becomes. Change at most three lines, add no imports, and \
don't touch tests.

Return JSON: {"bugs": [{"category": "snake_case_kind", "summary": "one sentence for the hiring team", \
"edits": [{"file": "...", "find": "...", "replace": "..."}]}]}"""

_DENY = {"os", "sys", "subprocess", "socket", "shutil", "pathlib", "open", "eval", "exec", "compile", "__import__",
         "importlib", "requests", "httpx", "urllib", "input", "globals", "locals", "setattr", "delattr", "breakpoint",
         "exit", "quit", "signal", "threading", "multiprocessing", "ctypes", "pickle", "marshal", "builtins"}


def _names(tree: ast.AST) -> set[str]:
    return {n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(tree) if isinstance(n, (ast.Name, ast.Attribute))}


def _imports(tree: ast.AST) -> set[str]:
    return {ast.dump(n) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))}


def screen(item: Any, files: dict[str, str], package: str | None = None) -> tuple[str | None, dict[str, Any] | None]:
    """Check a proposed bug before anything runs: (why it's refused, None) or (None, the candidate). It must
    be one to three exact edits to the project's code (not tests), change at most three lines, still parse,
    and add no import and nothing that reaches for files, processes or the network."""
    edits = item.get("edits") if isinstance(item, dict) else None
    if not isinstance(edits, list) or not 1 <= len(edits) <= 3:
        return "it needs one to three edits", None
    text = dict(files)
    changed = 0
    for e in edits:
        if not isinstance(e, dict) or not all(isinstance(e.get(k), str) for k in ("file", "find", "replace")):
            return "an edit isn't {file, find, replace}", None
        if e["file"] not in files or not _is_code(e["file"], package):
            return f"{e['file']} isn't one of the project's code files", None
        if not e["find"] or len(e["find"]) > 800 or len(e["replace"]) > 800:
            return "an edit is empty or too long", None
        n = text[e["file"]].count(e["find"])
        if n != 1:
            return f"its text to change appears {n} times in {e['file']}, not once", None
        old, new = e["find"].splitlines(), e["replace"].splitlines()
        changed += max(sum(1 for line in old if line not in new), sum(1 for line in new if line not in old))
        text[e["file"]] = text[e["file"]].replace(e["find"], e["replace"])
    if changed == 0:
        return "it changes nothing", None
    if changed > 3:
        return "it changes more than three lines", None
    for path in {e["file"] for e in edits}:
        try:
            tree = ast.parse(text[path])
        except SyntaxError:
            return f"{path} no longer parses", None
        before = ast.parse(files[path])
        if _imports(tree) - _imports(before):
            return "it adds an import", None
        if (_names(tree) - _names(before)) & _DENY:
            return "it reaches for files, processes or the network", None
    first = edits[0]
    line = files[first["file"]][:files[first["file"]].find(first["find"])].count("\n") + 1
    function = _function_at(files[first["file"]], line)
    category = re.sub(r"[^a-z0-9_]", "", str(item.get("category") or "proposed").lower().replace(" ", "_"))[:30]
    summary = re.sub(r"\s+", " ", str(item.get("summary") or "")).strip()[:200] or "proposed by the AI"
    stem = first["file"].rsplit("/", 1)[-1].removesuffix(".py")
    digest = hashlib.sha256(json.dumps(edits, sort_keys=True).encode()).hexdigest()[:6]
    where = f"{first['file']}:{line}" + (f" in {function}()" if function else "")
    return None, {"id": f"forge-{stem}-proposed-{digest}", "operator": "proposed", "category": category or "proposed",
                  "file": first["file"], "line": line, "function": function, "description": f"{where}: {summary}",
                  "edits": [{k: e[k] for k in ("file", "find", "replace")} for e in edits]}


async def propose(task_id: str, n: int = 6, *, chat=None, model: str | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Bugs an AI proposes for the task's code, screened (screen()). Returns (candidates, refused)."""
    from app.workspace import tasks
    files = tasks.repo_files(task_id)
    code = "\n\n".join(f"FILE {p}\n```python\n{t}```" for p, t in sorted(files.items()) if _is_code(p, None))
    messages = [{"role": "system", "content": PROPOSE_SYSTEM},
                {"role": "user", "content": f"{code}\n\nPropose {n} different bugs, each in a different function."}]
    try:       # light reasoning: the whole codebase is in the prompt, and heavy reasoning runs out of room
        data = _parse(await (chat or functools.partial(_chat, reasoning="low"))(messages, model, 0.8))
    except Exception as exc:
        return [], [{"id": "-", "description": "the AI's proposals", "reason": f"the model couldn't be reached ({str(exc)[:120]})"}]
    out, refused = [], []
    for item in ((data or {}).get("bugs") or [])[:n * 2] if isinstance(data, dict) else []:
        reason, candidate = screen(item, files)
        if candidate:
            out.append(candidate)
        else:
            summary = str(item.get("summary") or "")[:120] if isinstance(item, dict) else ""
            refused.append({"id": "-", "description": f"proposed: {summary}", "reason": reason})
    return out, refused


# ── calibrating ──────────────────────────────────────────────────────────────

EXPECTED_SOLVE = {1: 0.80, 2: 0.55, 3: 0.30}   # the share of candidates who fix a bug of each difficulty
PRIOR_ATTEMPTS = 4                              # how much that expectation weighs against real attempts
MIN_ATTEMPTS = 5                                # before the calibration changes a bug's difficulty


def solve_records(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One record per ticket a candidate reached in a graded interview (interview_rooms rows):
    {room, task_id, bug, solved, minutes}. Staff practice runs aren't interviews and aren't counted."""
    out = []
    for row in rows:
        fix = (((row.get("metadata") or {}).get("session") or {}).get("fix")) or {}
        g = fix.get("grading") or {}
        if g.get("status") != "graded":
            continue
        for t in g.get("tickets") or []:
            if t.get("status") in (None, "locked", "not_reached") or not t.get("bug"):
                continue
            out.append({"room": str(row.get("room_id") or ""), "task_id": fix.get("task_id") or g.get("task_id"),
                        "bug": t["bug"], "solved": t.get("state") == "fixed", "minutes": t.get("minutes")})
    return out


def _band(rate: float) -> int:
    """The difficulty whose expected solve rate is nearest."""
    return 1 if rate >= (EXPECTED_SOLVE[1] + EXPECTED_SOLVE[2]) / 2 else 2 if rate >= (EXPECTED_SOLVE[2] + EXPECTED_SOLVE[3]) / 2 else 3


def calibrate(task_id: str, records: list[dict[str, Any]], now: str | None = None) -> dict[str, Any]:
    """Real solve rates per bug, and what they say about its difficulty. The rate is weighed against what
    its declared difficulty expects (PRIOR_ATTEMPTS pretend attempts), so a few interviews don't swing it.
    From MIN_ATTEMPTS attempts on, a bug gets the difficulty its rate fits; one that plays two steps away
    from its declared difficulty, or that nobody fixed in twice that many attempts, is retired: interviews
    stop drawing it (tasks.usable_ladders)."""
    import datetime as dt
    import statistics
    from app.workspace import tasks
    mine = [r for r in records if r.get("task_id") == task_id]
    out: dict[str, Any] = {}
    for b in tasks.manifest(task_id)["bugs"]:
        rs = [r for r in mine if r["bug"] == b["id"]]
        if not rs:
            continue
        n, s = len(rs), sum(1 for r in rs if r["solved"])
        declared = int(b["difficulty"])
        posterior = (s + PRIOR_ATTEMPTS * EXPECTED_SOLVE[declared]) / (n + PRIOR_ATTEMPTS)
        level = _band(posterior) if n >= MIN_ATTEMPTS else None
        retired, reason = False, ""
        if level is not None and abs(level - declared) >= 2:
            retired, reason = True, f"fixed in {s} of {n} interviews ({s / n:.0%}): it plays like difficulty {level}, not {declared}"
        elif n >= 2 * MIN_ATTEMPTS and s == 0:
            retired, reason = True, f"nobody fixed it in {n} interviews, so the ticket may be misleading"
        minutes = [r["minutes"] for r in rs if r["solved"] and isinstance(r.get("minutes"), (int, float))]
        out[b["id"]] = {"attempts": n, "solved": s, "rate": round(s / n, 3), "posterior": round(posterior, 3),
                        "declared": declared, "difficulty": level, "retired": retired, "reason": reason,
                        "median_minutes": round(statistics.median(minutes), 1) if minutes else None}
    return {"task": task_id, "computed_at": now or dt.datetime.now(dt.timezone.utc).isoformat(),
            "interviews": len({r["room"] for r in mine}), "attempts": len(mine),
            "rules": {"expected_solve_rate": EXPECTED_SOLVE, "prior_attempts": PRIOR_ATTEMPTS,
                      "min_attempts": MIN_ATTEMPTS}, "bugs": out}


# ── the whole run ────────────────────────────────────────────────────────────

def save(task_id: str, name: str, data: dict[str, Any]) -> None:
    from app.workspace import tasks
    (tasks.TASKS_DIR / task_id / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


async def run(task_id: str, *, propose_n: int = 0, limit: int = 16, write: bool = True, chat=None, runner=None,
              workers: int | None = None, log=logger.info) -> dict[str, Any]:
    """Generate, try, keep, estimate and ticket new bugs for a task, and add them to forge.json (unless
    write=False: a dry run, which writes no tickets either). The validator must then prove them
    (scripts/bug_forge.py runs it). Returns what happened to every candidate."""
    import asyncio
    import datetime as dt
    from app.config import settings
    from app.workspace import tasks, validation
    if tasks.language(task_id) != "python":
        # The mutation operators and the screen for proposed bugs read Python's syntax tree.
        raise tasks.TaskError(f"Bug Forge only makes bugs for Python tasks so far; {task_id} is "
                              f"{tasks.language(task_id)}. Write its bugs by hand in manifest.json.")
    known = {b["id"] for b in tasks.manifest(task_id)["bugs"]}
    candidates = mutants(tasks.repo_files(task_id))
    refused: list[dict[str, Any]] = []
    if propose_n:
        proposed, refused = await propose(task_id, propose_n, chat=chat)
        candidates += proposed
    candidates = [c for c in candidates if c["id"] not in known]      # the same edits get the same id
    log(f"{len(candidates)} candidates; trying each one…")
    obs = trial(task_id, candidates, runner=runner, workers=workers)
    kept, rejected = judge(task_id, candidates, obs, limit)
    log(f"{len(kept)} kept after the tests; writing their tickets…" if write else f"{len(kept)} kept after the tests")
    new, dropped = [], []
    if write:
        gate = asyncio.Semaphore(1)          # one at a time: the free tier allows a few thousand tokens a minute

        async def one(c: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, str]:
            async with gate:
                fields, why = await write_ticket(task_id, c, obs[c["id"]], chat=chat)
            return c, fields, why
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        for c, fields, why in await asyncio.gather(*(one(c) for c in kept)):
            o = obs[c["id"]]
            if fields is None:
                dropped.append({"id": c["id"], "description": c["description"], "reason": why})
                continue
            est = validation.estimate(c["edits"], o["visible"], o["hidden"])
            new.append({"id": c["id"], "title": fields["title"], "difficulty": est["level"], "category": c["category"],
                        "operator": c["operator"], "where": c["description"], "estimate": est,
                        "ticket": {"title": fields["ticket_title"], "body": fields["ticket_body"]},
                        "edits": c["edits"], "hidden_tests": o["hidden"], "visible_fails": bool(o["visible"]),
                        "root_cause": fields["root_cause"], "probes": fields["probes"], "forged_at": now})
        record = tasks.forge_record(task_id) or {"task": task_id, "bugs": []}
        reasons: dict[str, int] = {}
        for r in [*refused, *rejected, *dropped]:
            key = re.sub(r"\d+", "N", r["reason"].split(" (")[0])
            reasons[key] = reasons.get(key, 0) + 1
        record.update(task=task_id, updated_at=now, model=settings.FORGE_MODEL, bugs=[*record.get("bugs", []), *new],
                      last_run={"at": now, "candidates": len(candidates), "added": len(new),
                                "set_aside": dict(sorted(reasons.items(), key=lambda kv: -kv[1]))})
        if new:
            save(task_id, tasks.FORGE_FILE, record)
    return {"candidates": len(candidates), "kept": [c["id"] for c in kept], "added": new,
            "rejected": [*refused, *rejected], "dropped": dropped, "observations": obs}


async def reticket(task_id: str, bug_ids: list[str], *, chat=None, runner=None, log=logger.info) -> dict[str, str]:
    """Write the tickets of forged bugs again, when a review of forge.json finds one wrong (or the writer
    has improved). Each bug runs once for its failing checks, then gets a new ticket, root cause and Defend
    questions; its edits and checks stay. Returns {id: "" when rewritten, or why it kept its old ticket}, and
    saves forge.json when any changed: the task must then be validated again."""
    import datetime as dt
    from app.workspace import tasks
    record = tasks.forge_record(task_id) or {"task": task_id, "bugs": []}
    by_id = {b["id"]: b for b in record.get("bugs") or []}
    unknown = [b for b in bug_ids if b not in by_id]
    if unknown:
        raise tasks.TaskError(f"Not bugs Bug Forge made for {task_id}: {', '.join(unknown)}.")
    obs = trial(task_id, [by_id[b] for b in bug_ids], runner=runner)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    out: dict[str, str] = {}
    for bug_id in bug_ids:
        b, o = by_id[bug_id], obs[bug_id]
        fields: dict[str, Any] | None = None
        if basic_reason(o) or o["hidden"] != sorted(b["hidden_tests"]):
            why = "it no longer breaks the checks it was proved with: validate the task first"
        else:
            fields, why = await write_ticket(task_id, {**b, "description": b.get("where") or b["id"]}, o, chat=chat)
        if fields:
            b.update(title=fields["title"], ticket={"title": fields["ticket_title"], "body": fields["ticket_body"]},
                     root_cause=fields["root_cause"], probes=fields["probes"], reticketed_at=now)
        out[bug_id] = why
        log(f"{bug_id}: " + (f"new ticket “{fields['ticket_title']}”" if fields else f"kept its ticket ({why})"))
    if any(why == "" for why in out.values()):
        record["updated_at"] = now
        save(task_id, tasks.FORGE_FILE, record)
    return out
