#!/usr/bin/env python3
"""Checks that frontend/src follows the interface rules (README, "Interface rules"; the sizes and colours
themselves are defined in frontend/src/index.css). Run it from anywhere inside the repo:

    python3 scripts/ui_checks.py                # every one of the 12 checks must print PASS (exit 0)
    python3 scripts/ui_checks.py --root DIR     # another copy of frontend/src

tests/test_ui_rules.py runs it with the test suite.

Each failure prints file:line and the text that broke the rule. When one fails, fix the code to the rule
(the README section gives the reason for each rule); extend an allow-list below only for a case of the same
kind as the ones already in it. The last block (not a check) counts how often each size token is used.
"""
from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

SIZES = "micro caption ui body title heading page page-lg display-s display-m display-l display-xl".split()

# Files whose every surface is dark (ink): grey text there is too dark to read, so only cream tiers and tints.
DARK_ONLY = {
    "components/InterviewRoom.jsx", "components/InterviewMonitor.jsx", "components/preflight.jsx",
    "components/integrity.jsx", "components/workspace/LiveWorkspace.jsx", "components/workspace/WorkspaceView.jsx",
    "components/workspace/AssistantPanel.jsx", "components/workspace/AssistantLog.jsx",
    "components/workspace/ReadCodeView.jsx", "components/workspace/CodeEditor.jsx",
    "components/workspace/RichReply.jsx", "components/workspace/ReplayView.jsx",
    "pages/staff/PracticePage.jsx", "pages/staff/ReplayPage.jsx", "components/RoomHelp.jsx",
}
# Clocks and timers: the only two-digit padding left.
TIMERS = {
    "components/interviews.jsx", "components/InterviewRoom.jsx", "components/InterviewMonitor.jsx",
    "components/workspace/WorkspaceView.jsx", "components/workspace/replay.js", "components/report/links.js",
}
# opacity-N on something that is not text: pulsing dots, grid backgrounds, ruler ticks, icon buttons, the
# lobby tour's miniature drawing, the +/- sign of a diff line. file → how many.
OPACITY_OK = {
    "components/InterviewMonitor.jsx": 2, "components/interviews.jsx": 1, "components/preflight.jsx": 1,
    "components/ui.jsx": 2, "components/visuals.jsx": 1, "components/workspace/AssistantPanel.jsx": 1,
    "components/workspace/WorkspaceView.jsx": 1, "pages/careers/CareersPages.jsx": 2,
}
# Sticky bars that are the top of their own screen: the app bar itself, the live monitor's tabs (a full-screen
# page with no app bar) and the careers site (its own navigation).
STICKY_OK = {"layout/AppShell.jsx", "components/InterviewMonitor.jsx", "pages/careers/CareersPages.jsx"}
APP_BAR = 14                      # the app bar is h-14 (56px): nothing inside the app shell sticks higher than top-14
TRACKING_OK = {"tracking-[0.08em]", "tracking-[-0.01em]", "tracking-[-0.02em]", "tracking-[-0.025em]", "tracking-normal"}

MINIATURE = re.compile(r"text-\[(?:8|8\.5|9)px\]")                      # the lobby tour's drawing of the workspace
TAG = re.compile(r"<([A-Za-z][\w.]*)[^<>]*$")


def strings(line: str):
    """The string literals on a line, left to right (same reading as retype.py)."""
    i = 0
    while i < len(line):
        quote = line[i]
        if quote in "\"'`":
            j = line.find(quote, i + 1)
            if j > 0:
                yield line[i + 1:j]
                i = j + 1
                continue
        i += 1


def on_graphic(line: str, start: int) -> bool:
    """True when the class at `start` sits on an icon component (<Check …>), an <input> or something aria-hidden."""
    tag = TAG.search(line[:start])
    return bool(tag and (tag.group(1)[0].isupper() or tag.group(1) in ("input", "svg"))) or "aria-hidden" in line


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    here = Path(__file__).resolve()
    repo = next((p for p in here.parents if (p / "frontend" / "src").is_dir()), here.parents[1])
    parser.add_argument("--root", default=str(repo / "frontend" / "src"))
    root = Path(parser.parse_args().root)
    if not root.is_dir():
        print(f"no such folder: {root}")
        return 2

    sources: dict[str, list[str]] = {}
    for path in sorted(p for p in root.rglob("*") if p.suffix in (".jsx", ".js", ".css")):
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".css":
            text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)   # comments name the old classes
        sources[path.relative_to(root).as_posix()] = text.split("\n")

    failures: dict[str, list[str]] = collections.defaultdict(list)
    checks: list[str] = []

    def check(name: str, pattern: str, allow=lambda rel, line, match: False) -> None:
        checks.append(name)
        regex = re.compile(pattern)
        for rel, lines in sources.items():
            for number, line in enumerate(lines, 1):
                for match in regex.finditer(line):
                    if not allow(rel, line, match):
                        failures[name].append(f"{rel}:{number}: {match.group(0)}")

    check("1  font sizes come from the twelve tokens (no text-[13px])",
          r"(?<![\w-])text-\[[0-9.]+(?:px|rem|em|vw|vh)\]",
          lambda rel, line, m: (rel == "components/preflight.jsx" and bool(MINIATURE.fullmatch(m.group(0))))
          or (rel == "pages/careers/CareersPages.jsx" and m.group(0) in ("text-[18vw]", "text-[240px]")))
    check("2  no Tailwind size names (text-xs, text-sm, text-lg …)",
          r"(?<![\w-])text-(?:xs|sm|base|lg|xl|[2-9]xl)(?![\w-])")
    check("3  capitals only through .eyebrow",
          r"(?<![\w:-])uppercase(?![\w-])",
          lambda rel, line, m: rel == "index.css" or (rel == "components/preflight.jsx" and bool(MINIATURE.search(line))))
    check("4  no ordinals dressed as data (01, Fig. 02, (01), superscripts)",
          r"Fig\. ?\d|\(0\d\)|\bidx\(|<Sup\b|>0\{|padStart\(2",
          lambda rel, line, m: m.group(0) == "padStart(2" and rel in TIMERS)
    check("5  slate-300 and slate-400 are for icons and separators, never for text",
          r"(?<![\w:-])text-slate-(?:300|400)(?![\w/-])",
          lambda rel, line, m: on_graphic(line, m.start()) or rel == "components/ui.jsx" or "bg-slate-950" in line)
    check("6  text on dark surfaces is cream, cream/80 or cream/60",
          r"text-cream/(?!60\b|80\b)\d+")
    check("7  no grey text in the dark screens",
          r"(?<![\w:-])text-slate-[4-9]00(?![\w/-])",
          lambda rel, line, m: rel not in DARK_ONLY)
    check("8  one label tracking",
          r"tracking-\[[^\]]+\]|tracking-(?:tighter|tight|wide|wider|widest)(?![\w-])",
          lambda rel, line, m: m.group(0) in TRACKING_OK or (rel == "components/ui.jsx" and m.group(0) == "tracking-wide"))
    # 9: judged per class string, because the fill and the text colour are two classes of one element
    name = "9  white text never sits on the bright accent (brand-500/600, signal-500)"
    checks.append(name)
    for rel, lines in sources.items():
        for number, line in enumerate(lines, 1):
            for classes in strings(line) if not rel.endswith(".css") else [line]:
                tokens = classes.replace(";", " ").split()
                if "text-white" in tokens and any(t in tokens for t in ("bg-brand-500", "bg-brand-600", "bg-signal-500")):
                    if not (rel == "index.css" and ".cta" in line):          # the CTA's arrow tile: an icon, no text
                        failures[name].append(f"{rel}:{number}: {classes.strip()[:90]}")
    check("10 accent text on light surfaces is brand-700 or signal-700 (500/600 only on icons)",
          r"(?<![\w:-])text-(?:brand-[56]00|signal-[56]00)(?![\w/-])",
          lambda rel, line, m: on_graphic(line, m.start()) or rel == "components/ui.jsx"
          or (rel == "pages/careers/CareersPages.jsx" and "group-hover:" in line))

    # 11: text is never dimmed with opacity
    name = "11 no opacity on text (only on graphics and disabled controls)"
    checks.append(name)
    regex = re.compile(r"(?<![\w:-])opacity-(?:[1-9]0|[1-9]5)(?![\w-])")
    for rel, lines in sources.items():
        hits = [(n, m.group(0)) for n, line in enumerate(lines, 1) for m in regex.finditer(line)]
        if len(hits) > OPACITY_OK.get(rel, 0):
            failures[name] += [f"{rel}:{n}: {text}" for n, text in hits] + [f"{rel}: {len(hits)} uses, {OPACITY_OK.get(rel, 0)} allowed"]

    # 12: a sticky bar or column starts below the app bar, never under it
    name = "12 nothing sticks under the app bar (sticky needs top-14 or more inside the app shell)"
    checks.append(name)
    top = re.compile(r"(?:[a-z0-9-]+:)*top-(\d+(?:\.\d+)?)")
    for rel, lines in sources.items():
        if rel in STICKY_OK or rel.endswith(".css"):
            continue
        for number, line in enumerate(lines, 1):
            for classes in strings(line):
                tokens = classes.split()
                if any(t.split(":")[-1] == "sticky" for t in tokens):
                    for token in tokens:
                        if top.fullmatch(token) and float(top.fullmatch(token).group(1)) < APP_BAR:
                            failures[name].append(f"{rel}:{number}: {token}")

    for name in checks:
        bad = failures.get(name, [])
        print(f"{'PASS' if not bad else 'FAIL'}  {name}")
        for item in bad[:25]:
            print(f"        {item}")
        if len(bad) > 25:
            print(f"        … and {len(bad) - 25} more")

    used = collections.Counter(m for lines in sources.values() for line in lines
                               for m in re.findall(rf"(?<![\w-])text-({'|'.join(sorted(SIZES, key=len, reverse=True))})(?![\w-])", line))
    print("—" * 40)
    print("size tokens in use: " + " · ".join(f"{s} {used.get(s, 0)}" for s in SIZES))
    return 1 if any(failures.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
