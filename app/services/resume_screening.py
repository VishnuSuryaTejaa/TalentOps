"""Resume screening rules: what a job asks for, what the resume shows, and the score.

The language model never writes a score. It reads the resume against a fixed list of requirements and
quotes the lines that support each one. Everything else happens here, in plain code:

1. ``criteria_from_text()`` splits the job post into requirements: must-haves and preferred ones, the
   way job posts separate minimum from preferred qualifications. Every applicant for a job is judged
   against the same list.
2. ``redact()`` removes what must not matter (name, contact details, links, date of birth, gender,
   marital status, nationality, religion, pronouns, past years of study) before the model sees the resume.
3. ``verify()`` keeps a rating only when its quote is really in the resume. A skill that only appears
   in a list of skills counts as "listed", never as "used"; a line pasted from the job post counts
   for nothing.
4. ``score()`` gives the grade from the must-haves first, then places the 0-100 number inside that
   grade with fixed weights, so preferred extras can never make up for a missing must-have.

It orders the recruiter's reading. Nobody is rejected here: a missing requirement means the resume
doesn't show it, which is something to ask about.

Left out on purpose: career gaps, how recent a skill is, years above what the job asks for, the
prestige of a school or employer, and how similar the wording is to the job post. They favour some
groups over others or reward copying the job post, and say little about the work.

Where the design comes from (what vendors publish about their own products):
- grades from required, then preferred qualifications: Workday HiredScore's A-D grades, and Oracle
  Taleo, where a missed "desired" criterion never rejects anyone;
- evidence quoted from the resume for each criterion: Ashby's AI-assisted application review;
- no names or contact details, and no automatic rejection: Greenhouse Talent Matching, Ashby;
- no credit for how recent a skill is: Workday Candidate Skills Match.
Nobody publishes the exact weights, so the numbers below (points, 3 to 1, the score ranges) are ours.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from typing import Any

from app.services.evidence import locate

METHOD = "requirements-v1"            # stored with each result; older results have no method

LEVELS = ("none", "listed", "used", "strong")
LEVEL_POINTS = {"none": 0.0, "listed": 0.4, "used": 0.85, "strong": 1.0}
KNOWLEDGE_LISTED = 0.6                # "familiarity with Git" asks for knowledge, so naming it says more
MUST_WEIGHT = 3.0
PREFERRED_WEIGHT = 1.0
SHORT_YEARS_FLOOR = 0.5               # far below the years asked for still keeps half the points
STRONG_AVERAGE = 75                   # a strong match also needs this weighted average
# The number always agrees with the grade, so sorting by score never puts a missing must-have first.
RANGES = {"strong_match": (75, 100), "match": (55, 74), "weak_match": (30, 54), "not_a_match": (0, 29)}
MAX_CRITERIA = 14
MAX_RESUME_CHARS = 12000
MIN_RESUME_WORDS = 40                 # fewer than this: the file wasn't read properly

_PREFERRED = re.compile(r"\b(nice[ -]to[ -]haves?|good[ -]to[ -]haves?|preferred|prefer(?:ably)?|bonus|desirable|desired|"
                        r"optional|is a plus|a plus|an advantage|advantageous|ideally)\b", re.I)
_REQUIRED = re.compile(r"\b(must[ -]haves?|required|requirements?|minimum|essential|basic qualifications?|you have|"
                       r"you(?:'|’)ll need|what we need|what you need|(?:what )?you(?:'|’)?(?:ll)? bring|qualifications?)\b", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•●▪◦–—]|\d{1,2}[.)])\s+")
# A heading that says which kind of requirement follows, with or without text after it on the same line.
_INLINE_LABEL = re.compile(r"^\s*(must[ -]haves?|required|minimum(?: qualifications?)?|essential|nice[ -]to[ -]haves?|"
                           r"good[ -]to[ -]haves?|preferred(?: qualifications?)?|bonus|desirable|optional)\s*[:\-–—]\s*", re.I)
_OTHER_HEADING = re.compile(r"^\W*(about|responsibilit|what you(?:'|’)?(?:ll| will) do|benefits|perks|what we offer|"
                            r"the role|our team|how to apply|salary|compensation)", re.I)
# Asked of the candidate, because a resume rarely says it (what application forms call knockout questions).
_ASK = re.compile(r"\b(work (?:authori[sz]ation|permit)|right to work|authori[sz]ed to work|visa|sponsorship|relocat\w*|"
                  r"notice period|willing(?:ness)? to|able to (?:work|travel|join|commute)|travel up to|on[- ]?call|"
                  r"shifts|shift work|night shift|immediate joiner|background check|driving licen[cs]e|"
                  r"(?<!high )availab\w+ (?:to|for)|on-?site|hybrid (?:work\w*|role|schedule|model|office)|(?:based|located|reside|residing) in)\b", re.I)
# Measured by the interview. A resume can only claim them.
_SOFT = re.compile(r"\b(communicat\w+|interpersonal|team ?player|team ?work|collaborat\w+|self[- ](?:starter|motivated|driven)|"
                   r"attitude|passion\w*|curio\w+|work ethic|problem[- ]solv\w+|detail[- ]oriented|attention to detail|"
                   r"adaptab\w+|fast[- ]paced|positive|proactive|ownership|empath\w+|relationship[- ]build\w+|independent\w*)\b", re.I)
_FILLER = {"a", "an", "and", "the", "of", "in", "to", "with", "for", "or", "is", "are", "be", "have", "has", "you", "your",
           "we", "strong", "excellent", "good", "great", "solid", "proven", "skills", "skill", "ability", "abilities",
           "able", "both", "written", "verbal", "spoken", "english", "mindset", "work", "working", "well", "under",
           "pressure", "environment", "high", "sense", "analytical", "thinking", "must", "required", "plus", "people",
           "others", "teams", "team", "across", "clear", "clearly", "learn", "learning", "new", "things", "as", "part"}
_HEADING_WORDS = _FILLER | {"qualification", "qualifications", "requirement", "requirements", "experience", "technical", "key", "basic",
                            "additional", "other", "job", "role", "candidate", "profile", "knowledge", "criteria", "what", "need"}
_KNOWLEDGE = re.compile(r"^(?:\w+ )?(?:familiar\w*|knowledge|understanding|awareness|exposure|aware)\b", re.I)
_YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)\b", re.I)
_WORD = re.compile(r"[A-Za-z0-9+#.]+")
_NUMBERS = {w: str(i) for i, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1)}
_NUMBER_YEARS = re.compile(r"\b(" + "|".join(_NUMBERS) + r")\b(?=\s*(?:\+|or more|plus)?\s*(?:years?|yrs?)\b)", re.I)
# AI-written job posts and PDFs use look-alike hyphens and spaces ("Nice\u2011to\u2011have"). One character for one.
_PLAIN = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2212": "-", "\u00ad": "-", "\u00a0": " ", "\u202f": " ", "\u2009": " "})


def plain(text: str) -> str:
    return (text or "").translate(_PLAIN)


# ── 1. what the job asks for ─────────────────────────────────────────────────

def fingerprint(job: dict[str, Any]) -> str:
    """Changes when the job post's wording does, so the requirements are read again."""
    text = "\n".join(str(job.get(k) or "") for k in ("title", "description", "requirements"))
    return hashlib.sha256(f"{METHOD}\n{text}".encode()).hexdigest()[:16]


def _years_asked(text: str) -> int | None:
    found = _YEARS.search(_NUMBER_YEARS.sub(lambda m: _NUMBERS[m.group(1).lower()], text))
    return int(found.group(1)) if found and 0 < int(found.group(1)) <= 30 else None


def _only_soft(text: str) -> bool:
    if not _SOFT.search(text):
        return False
    rest = [w.strip(".").lower() for w in _WORD.findall(_SOFT.sub(" ", text))]
    return len([w for w in rest if w and w not in _FILLER]) <= 1


def make_criterion(text: str, must_have: bool) -> dict[str, Any] | None:
    """One requirement. `check` says where it is settled: the resume, the interview, or by asking."""
    text = re.sub(r"\s+", " ", plain(text)).strip(" .;:-–—*•")[:240]
    if len(text) < 2:
        return None
    check = "ask" if _ASK.search(text) else "interview" if _only_soft(text) else "resume"
    return {"text": text, "must_have": must_have, "check": check, "years": _years_asked(text)}


def number(criteria: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop repeats, keep must-haves first when there are too many, and give each an id."""
    seen, kept = set(), []
    for c in criteria:
        key = re.sub(r"\W+", " ", c["text"].lower()).strip()
        if key and key not in seen:
            seen.add(key)
            kept.append(c)
    kept = sorted(kept, key=lambda c: not c["must_have"])[:MAX_CRITERIA]
    return [{"id": f"r{i}", **c} for i, c in enumerate(kept, 1)]


def _is_heading(line: str) -> bool:
    """"Preferred qualifications" is a heading. "Nice to have: Kubernetes" and "Go preferred" are requirements."""
    if line.endswith(":") or (_OTHER_HEADING.match(line) and len(line.split()) <= 5):
        return True
    if not (_PREFERRED.search(line) or _REQUIRED.search(line)):
        return False
    rest = _REQUIRED.sub(" ", _PREFERRED.sub(" ", line))
    return not any(w.strip(".").lower() not in _HEADING_WORDS for w in _WORD.findall(rest) if w.strip("."))


def criteria_from_text(requirements: str) -> list[dict[str, Any]]:
    """The requirements field, line by line. A heading or a word such as "preferred" marks nice-to-haves;
    anything else is a must-have. Returns [] for one block of prose, which the model then has to split."""
    out: list[dict[str, Any]] = []
    lines = [ln for ln in plain(requirements).splitlines() if ln.strip()]
    must, skipping = True, False
    for raw in lines:
        bullet = bool(_BULLET.match(raw))
        line = re.sub(r"[*_#]{1,3}", "", _BULLET.sub("", raw)).strip()
        label = _INLINE_LABEL.match(line)
        if not bullet and _is_heading(line):
            skipping = bool(_OTHER_HEADING.match(line))
            must = not _PREFERRED.search(line)
            continue
        if skipping:
            continue
        this_must = must
        if label:
            this_must = not _PREFERRED.search(label.group(1))
            line = line[label.end():]
        elif _PREFERRED.search(line):
            this_must = False
        c = make_criterion(line, this_must)
        if c:
            out.append(c)
    if len(out) < 2 and not any(_BULLET.match(ln) for ln in lines):
        return []
    return number(out)


def role_only(title: str) -> list[dict[str, Any]]:
    """For a post that lists nothing a resume can show: check the role itself rather than nothing."""
    title = re.sub(r"\s+", " ", plain(title)).strip()[:120]
    return [{"text": f"Work experience relevant to this role: {title}", "must_have": True, "check": "resume", "years": None,
             "assumed": True}] if title else []


def criteria_from_model(data: dict[str, Any], job_text: str) -> list[dict[str, Any]]:
    """The model's split of a prose job post. A requirement the post doesn't mention is dropped."""
    words = {w.lower().strip(".") for w in _WORD.findall(plain(job_text))}
    out = []
    for item in data.get("requirements") or []:
        if not isinstance(item, dict):
            continue
        text = plain(str(item.get("text") or ""))
        content = [w.lower().strip(".") for w in _WORD.findall(text)]
        content = [w for w in content if w and w not in _FILLER]
        if not content or sum(w in words for w in content) / len(content) < 0.6:
            continue
        c = make_criterion(text, bool(item.get("must_have", True)))
        if c:
            out.append(c)
    return number(out)


# ── 2. what the model may see ────────────────────────────────────────────────

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_LINK = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin|github|gitlab|behance|medium|leetcode|hackerrank|kaggle)\.com/\S+", re.I)
_PHONE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{8,16}\d(?!\w)")
_PERSONAL = re.compile(r"^[^\S\n]*(?:[-*•●▪][^\S\n]*)?(?:date of birth|d\.?o\.?b\.?|birth ?date|age|gender|sex|marital status|nationality|"
                       r"citizenship|religion|caste|father(?:'|’)?s name|mother(?:'|’)?s name|spouse(?:'|’)?s name|"
                       r"(?:permanent |home |current )?address|passport(?: no\.?| number)?|pronouns)[^\S\n]*[:\-–][^\n]*$", re.I | re.M)
_PRONOUN = re.compile(r"\((?:she|he|they)\s*/\s*(?:her|him|them)(?:\s*/\s*\w+)?\)|\b(?:she/her|he/him|they/them)\b", re.I)


def _hide_study_years(text: str, today: dt.date) -> str:
    """Past years under an education heading say how old someone is. A year still to come stays: it shows
    they are studying now, which internships ask for."""
    for kind, start, end in reversed(sections(text)):
        if kind == "education":
            text = text[:start] + re.sub(r"(?<!\d)(?:19|20)\d\d(?!\d)", lambda m: m.group(0) if int(m.group(0)) > today.year
                                         else "[year]", text[start:end]) + text[end:]
    return text


def redact(text: str, name: str = "", today: dt.date | None = None) -> str:
    """The resume without the candidate's name, contact details, personal particulars and past study years."""
    text = plain(text).replace("\r\n", "\n").replace("\r", "\n")[:MAX_RESUME_CHARS]
    text = _PERSONAL.sub("", text)
    text = _PRONOUN.sub("", text)
    text = _EMAIL.sub("[email]", text)
    text = _LINK.sub("[link]", text)
    # Year ranges such as "2019 - 2022" look a little like phone numbers: ask for 10 digits or more.
    text = _PHONE.sub(lambda m: "[phone]" if sum(ch.isdigit() for ch in m.group(0)) >= 10
                      and not re.search(r"(?:19|20)\d\d\s*[-–]\s*(?:19|20)\d\d", m.group(0)) else m.group(0), text)
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    if parts:
        text = re.sub(r"(?<!\w)" + r"\s+".join(map(re.escape, parts)) + r"(?!\w)", "[name]", text, flags=re.I)
        # On their own, parts of a name can be ordinary words, so they only go from the top of the page.
        head, sep, rest = text.partition("\n\n") if "\n\n" in text[:400] else (text[:200], "", text[200:])
        for p in (p for p in parts if len(p) >= 3):
            head = re.sub(rf"(?<!\w){re.escape(p)}(?!\w)", "[name]", head, flags=re.I)
        text = head + sep + rest
    text = _hide_study_years(text, today or dt.date.today())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── 3. checking what the model says ──────────────────────────────────────────

_SECTIONS = {
    "skills": r"(?:technical |key |core |professional |it )?(?:skills?|competenc(?:y|ies)|technologies|tech stack|tools)(?: (?:&|and) (?:tools|technologies|skills|expertise))?",
    "experience": r"(?:work |professional |relevant |industry )?(?:experience|employment(?: history)?|work history|career history|internships?)",
    "projects": r"(?:personal |academic |key |selected )?projects?",
    "education": r"education(?:al background| and training)?|academics?|academic background|qualifications",
    "summary": r"(?:professional |career )?(?:summary|objective|profile)|about(?: me)?",
    "other": r"certifications?|courses?|achievements?|awards?|publications?|languages|interests|hobbies|references|volunteer(?:ing)?|declaration",
}
_SECTION_LINE = re.compile(r"^[^\S\n]*(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _SECTIONS.items()) + r")[^\S\n]*:?[^\S\n]*$", re.I | re.M)


def sections(text: str) -> list[tuple[str, int, int]]:
    """(section, start, end) for each heading that stands on a line of its own."""
    marks = [(m.lastgroup or "other", m.start(), m.end()) for m in _SECTION_LINE.finditer(text)]
    return [(kind, end, marks[i + 1][1] if i + 1 < len(marks) else len(text)) for i, (kind, _, end) in enumerate(marks)]


def _section_at(text: str, pos: int) -> str:
    return next((kind for kind, start, end in sections(text) if start <= pos < end), "")


def _is_list(line: str) -> bool:
    """A run of names ("Python, FastAPI, Docker"), rather than a sentence about doing something."""
    items = [i for i in re.split(r"[,|•·/;]|\s{2,}", re.sub(r"^[^:]{1,40}:", "", line)) if i.strip()]
    return len(items) >= 3 and sum(len(i.split()) for i in items) / len(items) <= 2.5


def find_quote(quote: str, text: str) -> tuple[int, int] | None:
    """Where the quote is in the resume. One or two words must match exactly; longer ones go through
    the same matching as interview evidence."""
    quote = re.sub(r"\s+", " ", plain(quote)).strip(" \"'“”.,;")
    if not quote:
        return None
    if len(quote.split()) < 3:
        found = re.search(r"(?<![\w+#])" + r"\s+".join(map(re.escape, quote.split())) + r"(?![\w+#])", text, re.I)
        return found.span() if found else None
    return locate(quote, text)


def _copied(quote: str, job_text: str) -> bool:
    """The resume repeats a line of the job post word for word."""
    words = re.findall(r"\w+", quote.lower())
    job = " ".join(re.findall(r"\w+", job_text.lower()))
    return len(words) >= 8 and f" {' '.join(words)} " in f" {job} "


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_WHEN = r"(?:(?P<{p}m>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s*(?:'|’)?|(?P<{p}n>0?[1-9]|1[0-2])\s*/\s*)?(?P<{p}y>(?:19|20)\d\d)"
_RANGE = re.compile(_WHEN.format(p="a") + r"\s*(?:-|–|—|to|until|till)\s*(?:" + _WHEN.format(p="b")
                    + r"|(?P<now>present|current|now|today|ongoing|till date|date))", re.I)


def years_worked(text: str, today: dt.date | None = None) -> float | None:
    """Years covered by the dates under an experience heading, overlaps counted once. None when there are
    no such dates: unknown is never treated as zero. Education dates are not looked at."""
    today = today or dt.date.today()
    now = today.year * 12 + today.month
    spans = []
    for kind, start, end in sections(text):
        if kind != "experience":
            continue
        for m in _RANGE.finditer(text[start:end]):
            def month(p: str, default: int) -> int:
                name, num = m.group(f"{p}m"), m.group(f"{p}n")
                return _MONTHS[name.lower()[:3]] if name else int(num) if num else default
            a = int(m.group("ay")) * 12 + month("a", 1)
            b = now if m.group("now") else int(m.group("by")) * 12 + month("b", 12)
            if a <= b and a <= now:
                spans.append((a, min(b, now)))
    if not spans:
        return None
    months, reach = 0, 0
    for a, b in sorted(spans):
        months += max(0, b - max(a, reach + 1) + 1)
        reach = max(reach, b)
    return round(months / 12, 1)


_INJECTION = re.compile(r"\b(?:ignore|disregard|forget)\b[^.\n]{0,40}\b(?:instructions?|prompts?|rules)\b|"
                        r"\b(?:rate|score|rank|mark)\b[^.\n]{0,30}\b(?:this candidate|this resume|me)\b[^.\n]{0,40}\b(?:high\w*|100|strong|top|best)\b|"
                        r"\byou are (?:an? )?(?:ai|assistant|language model|recruiter)\b", re.I)


def verify(criteria: list[dict[str, Any]], answer: dict[str, Any], resume: str, job_text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """One row per requirement with a level the resume supports, and what had to be thrown away."""
    by_id: dict[str, dict[str, Any]] = {}
    for item in answer.get("ratings") or []:
        if isinstance(item, dict):
            by_id.setdefault(str(item.get("id") or "").strip().lower(), item)
    worked = years_worked(resume)
    dropped = {"not_found": 0, "copied": 0}
    rows = []
    for c in criteria:
        row = {**c, "level": "none", "quotes": []}
        if c["check"] != "resume":
            rows.append({**row, "level": None})
            continue
        item = by_id.get(c["id"]) or {}
        claimed = str(item.get("level") or "none").lower()
        claimed = claimed if claimed in LEVELS else "none"
        quotes = item.get("quotes")
        quotes = quotes if isinstance(quotes, list) else [quotes] if quotes else []
        best = "none"
        for q in quotes[:3]:
            span = find_quote(str(q), resume)
            if not span:
                dropped["not_found"] += 1
                continue
            start, end = resume.rfind("\n", 0, span[0]) + 1, resume.find("\n", span[1])
            line = resume[start:end if end >= 0 else len(resume)]
            if _copied(line, job_text) or _copied(resume[span[0]:span[1]], job_text):
                dropped["copied"] += 1
                continue
            where = _section_at(resume, span[0])
            # Education and certificates are facts; a skill in a list or a summary is a claim.
            only_claimed = where in ("skills", "summary") or (where not in ("education", "other") and _is_list(line))
            level = min(claimed, "listed", key=LEVELS.index) if only_claimed else claimed
            best = max(best, level, key=LEVELS.index)
            if level != "none":
                row["quotes"].append(re.sub(r"\s+", " ", resume[span[0]:span[1]])[:240])
        row["level"] = best
        if c["years"] and best != "none":
            row["years_found"] = worked
        rows.append(row)
    return rows, dropped


# ── 4. the score ─────────────────────────────────────────────────────────────

def points(row: dict[str, Any]) -> float:
    """0-1 for one requirement. Falling short of the years asked for lowers it in proportion, down to half;
    having more than asked adds nothing, and unreadable dates change nothing."""
    p = KNOWLEDGE_LISTED if row["level"] == "listed" and _KNOWLEDGE.match(row["text"]) else LEVEL_POINTS[row["level"] or "none"]
    found, asked = row.get("years_found"), row.get("years")
    if asked and found is not None and found < asked:
        p *= SHORT_YEARS_FLOOR + (1 - SHORT_YEARS_FLOOR) * found / asked
    return p


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _met(row: dict[str, Any]) -> bool:
    """The resume shows it, with at least half of any years asked for."""
    found, asked = row.get("years_found"), row.get("years")
    return row["level"] not in (None, "none") and not (asked and found is not None and found < asked / 2)


def grade(judged: list[dict[str, Any]], average: float) -> str:
    """Must-haves decide first; preferred ones only separate a strong match from a match."""
    preferred = [r for r in judged if not r["must_have"]]
    gate = [r for r in judged if r["must_have"]] or judged
    met = sum(_met(r) for r in gate)
    proven = sum(_met(r) and r["level"] in ("used", "strong") for r in gate)      # more than a name in a list
    short = any(r.get("years") and r.get("years_found") is not None and r["years_found"] < r["years"] for r in gate)
    if met == len(gate) and proven * 2 >= len(gate):
        extras = sum(_met(r) for r in preferred) * 2 >= len(preferred)
        assumed = any(r.get("assumed") for r in gate)       # nothing was asked for, so nothing strong can be said
        strong = average >= STRONG_AVERAGE and proven * 4 >= len(gate) * 3 and extras and not short and not assumed
        return "strong_match" if strong else "match"
    return "weak_match" if met * 2 > len(gate) else "not_a_match"


def score(rows: list[dict[str, Any]], dropped: dict[str, int] | None = None, resume: str = "") -> dict[str, Any]:
    """The screening result: score, match, reasons, and things for the recruiter to check."""
    dropped = dropped or {}
    judged = [r for r in rows if r["check"] == "resume"]
    if not judged:
        raise ValueError("The job post has no requirement a resume can show. Add some and run it again.")
    weight = {r["id"]: MUST_WEIGHT if r["must_have"] else PREFERRED_WEIGHT for r in judged}
    average = 100 * sum(weight[r["id"]] * points(r) for r in judged) / sum(weight.values())
    match = grade(judged, average)
    low, high = RANGES[match]
    value = min(max(round(average), low), high)

    must = [r for r in judged if r["must_have"]]
    preferred = [r for r in judged if not r["must_have"]]
    missing = [r for r in must if r["level"] == "none"]
    claimed = [r for r in must if r["level"] == "listed"]

    summary = []
    if must:
        summary.append(f"The resume shows {len(must) - len(missing)} of {_n(len(must), 'must-have')}"
                       + (f" and {sum(r['level'] != 'none' for r in preferred)} of {len(preferred)} preferred." if preferred else "."))
    else:
        summary.append(f"The resume shows {sum(r['level'] != 'none' for r in preferred)} of {_n(len(preferred), 'preferred requirement')}.")
    if claimed:
        summary.append(f"{_n(len(claimed), 'must-have')} {'is' if len(claimed) == 1 else 'are'} only listed, with no example of using "
                       f"{'it' if len(claimed) == 1 else 'them'}.")

    strengths = [r["text"] for r in sorted(judged, key=lambda r: (-LEVELS.index(r["level"]), not r["must_have"]))
                 if r["level"] in ("used", "strong")][:5]
    gaps = [f"Not shown: {r['text']}" for r in missing]
    gaps += [f"Years: {r['years_found']:g} of work in total, {r['years']} asked for ({r['text']})" for r in judged
             if r.get("years") and r.get("years_found") is not None and r["years_found"] < r["years"]]
    gaps += [f"Only listed: {r['text']}" for r in claimed]

    checks = []
    if any(r.get("assumed") for r in judged):
        checks.append("The job lists no requirement a resume can show, so only the role itself was checked. Add requirements for a useful result.")
    if len(missing) == 1 and len(must) > 1:
        instead = [{**r, "level": "used", "years_found": None} if r is missing[0] else r for r in judged]
        if grade(instead, average) != "weak_match":
            checks.append(f"One must-have away from a match: {missing[0]['text']}. The resume may just not mention it, so ask.")
    if dropped.get("copied"):
        checks.append("Lines copied word for word from the job post were not counted.")
    if dropped.get("not_found"):
        checks.append(f"{_n(dropped['not_found'], 'quote')} from the AI could not be found in the resume and "
                      f"{'was' if dropped['not_found'] == 1 else 'were'} not counted.")
    if _INJECTION.search(resume):
        checks.append("The resume has text that reads like instructions to an AI. It can't change the score.")
    if any(r.get("years") and r["level"] != "none" and r.get("years_found") is None for r in judged):
        checks.append("Years of experience couldn't be read from the resume's dates. Check them yourself.")

    return {
        "score": value,
        "recommendation": match,
        "summary": " ".join(summary)[:600],
        "strengths": [s[:200] for s in strengths],
        "gaps": [g[:200] for g in gaps[:5]],
        "requirements": [{k: r.get(k) for k in ("id", "text", "must_have", "check", "years", "level", "quotes", "years_found")}
                         for r in rows],
        "checks": checks,
        "method": METHOD,
    }
