"""Check an AI review comment against its context pack: every number must come from a cited fact.

Product code, no network. This is the guard that makes "cite every number" mechanical rather than
a request to the model. Rules:

1. The comment has the required fields with the right types (else `fail_schema`).
2. Every fact id it cites, inline as [F3] or in `cited_facts`, exists in the pack (else `fail_bad_fact_id`).
3. Every number matches a fact the comment cites (else `fail_uncited_number`). A number is first
   compared with the facts cited in its own sentence, then with any fact cited elsewhere in the
   comment, so a number may be restated later ("keep it at or below 12% of NAV") once it is cited.

"Matches" allows for rounding to the precision written ($79.47, 5.0%, 1.8 points, $26.9m) and for
signs (a -1.6% change may be written "falls 1.6%"). Numbers that are identifiers rather than
quantities (cell addresses, quarters, dates, file versions, fact ids, trade numbers) are ignored,
and a number that a cited fact's description or text value states as a quantity ("1% higher",
"divide by 100") counts as cited, in the same unit. Identifiers in a fact do not count: citing a fact
about Valuation!C16 does not support "falls 16%" (it did until 2026-12-24).

Changed after the first live dev run (2026-11-17): the same-sentence rule rejected restatements and
trade ids; the real catches (a 100x slip, "0.1 points" for 10 points, numbers read from document
text) still fail.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

SEVERITIES = ("critical", "high", "medium", "low")
TEXT_FIELDS = ("title", "explanation", "impact", "fix")
BODY_FIELDS = ("explanation", "impact", "fix")
FACT_REF = re.compile(r"\[(F\d+(?:\s*,\s*F\d+)*)\]")

# Things that look like numbers but are identifiers: removed before numbers are read.
IDENTIFIERS = [
    re.compile(r"\[F\d+(?:\s*,\s*F\d+)*\]"),  # fact ids
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),  # dates
    re.compile(r"\b(?:19|20)\d\d\s*Q[1-4]\b|\bQ[1-4]\s*(?:19|20)\d\d\b", re.I),  # quarters
    # Sheet!A1 or 'Cash Flow'!A1. An unquoted name has no spaces: allowing them let "3,886.79 [F1] but
    # stops before Valuation!H7" swallow the "79" (the fact id is removed first), leaving "3,886".
    re.compile(r"(?:'[^'\n]*'|\b[A-Za-z_][\w.]*)!\$?[A-Z]{1,3}\$?\d+\b"),
    re.compile(r"\b\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?\b"),  # A1, B3:F3
    re.compile(r"\S+\.(?:xlsx|xlsm|xls|md|csv|json)\b", re.I),  # file names
    re.compile(r"\bv\d+\b", re.I),  # versions
    re.compile(r"\btrades?\s+(?:id\s+)?#?\d+\b", re.I),  # trade numbers
    re.compile(r"\b(?:19|20)\d\d\b(?![.,]\d|\s*%)"),  # bare years
]
TRADE_ID = re.compile(r"\btrades?\s+(?:id\s+)?#?(\d+)\b", re.I)
NUMBER = re.compile(
    r"(?P<dollar>\$)?(?P<sign>[-−])?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(?P<suffix>%|percentage points?|points?|pts?|pp|bps?|basis points?|bn|billion|m\b|mn|million|k\b|x\b)?",
    re.I,
)
SCALE = {"bn": 1e9, "billion": 1e9, "m": 1e6, "mn": 1e6, "million": 1e6, "k": 1e3}


@dataclass
class Written:
    text: str
    value: float  # in the units the comment uses (12.3 for "12.3%")
    decimals: int
    kind: str  # "pct", "points", "bps", "money", "plain", "multiple"
    scale: float = 1.0


@dataclass
class CheckResult:
    status: str  # pass | fail_schema | fail_bad_fact_id | fail_uncited_number
    problems: list[str] = field(default_factory=list)
    numbers_checked: int = 0
    cited: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def to_dict(self) -> dict:
        return asdict(self)


def _facts(pack: Any) -> dict[str, dict]:
    facts = pack["facts"] if isinstance(pack, dict) else [asdict(f) for f in pack.facts]
    return {f["id"]: f for f in facts}


def cited_ids(text: str) -> list[str]:
    return [i.strip() for m in FACT_REF.finditer(text) for i in m.group(1).split(",")]


def numbers(text: str) -> list[Written]:
    """Quantities written in `text` (identifiers removed)."""
    for pat in IDENTIFIERS:
        text = pat.sub(" ", text)
    out = []
    for m in NUMBER.finditer(text):
        # skip digits glued to letters (e.g. "Q3" leftovers, "F7", "10-K")
        before = text[m.start() - 1] if m.start() else " "
        if before.isalpha() or (before in "_-" and not m.group("sign")):
            continue
        raw = m.group("num").replace(",", "")
        value = float(raw)
        if m.group("sign"):
            value = -value
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        suffix = (m.group("suffix") or "").lower().strip()
        if suffix == "%":
            kind = "pct"
        elif suffix.startswith(("percentage point", "point", "pt", "pp")):
            kind = "points"
        elif suffix.startswith(("bp", "basis")):
            kind = "bps"
        elif suffix == "x":
            kind = "multiple"
        elif m.group("dollar"):
            kind = "money"
        else:
            kind = "plain"
        out.append(Written(m.group(0).strip(), value, decimals, kind, SCALE.get(suffix, 1.0)))
    return out


def _tolerance(w: Written) -> float:
    return 0.5 * 10**-w.decimals * w.scale * 1.0001 + 1e-12


def matches(w: Written, fact: dict) -> bool:
    """Could `w` be a rounded writing of this fact's value?"""
    v = fact.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    unit = fact.get("unit")
    if w.kind == "pct" and unit in ("pct", "pct_points"):
        candidates = [v * 100]
    elif w.kind == "points" and unit in ("pct_points", "pct"):
        candidates = [v * 100]
    elif w.kind == "bps" and unit in ("pct_points", "pct"):
        candidates = [v * 10000]
    elif w.kind == "pct" and unit not in ("pct", "pct_points"):
        return False
    elif unit in ("pct", "pct_points"):
        candidates = [v] if w.kind == "plain" else []  # a fraction written plainly, e.g. "0.18"
    else:
        # money, counts and plain numbers; model money is often in USD millions
        candidates = [v, v * 1e6] if w.scale != 1.0 else [v]
    written = w.value * w.scale
    tol = _tolerance(w)
    return any(abs(abs(written) - abs(c)) <= tol for c in candidates)


def _in_fact_text(w: Written, fact: dict) -> bool:
    """Does the fact's own wording state this quantity? Cell addresses, dates and file names do not count."""
    value = fact.get("value") if isinstance(fact.get("value"), str) else ""
    text = f"{fact.get('text', '')} {value}"
    if w.kind == "plain" and any(int(t) == w.value for t in TRADE_ID.findall(text)):
        return True  # "trades 11 and 12": only the first number is recognised as a trade id in the comment
    return any(
        s.kind == w.kind and abs(abs(s.value * s.scale) - abs(w.value * w.scale)) <= 1e-9 * max(1.0, abs(s.value))
        for s in numbers(text)
    )


def _sentences(text: str) -> list[str]:
    # split after . ! ? or newlines, but not inside numbers like 12.3 or $1.25
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(\[$])|\n+", text) if s.strip()]


def check_schema(comment: Any) -> list[str]:
    if not isinstance(comment, dict):
        return ["comment is not an object"]
    problems = []
    for k in TEXT_FIELDS:
        if not isinstance(comment.get(k), str) or not comment[k].strip():
            problems.append(f"missing or empty field: {k}")
    if comment.get("severity") not in SEVERITIES:
        problems.append(f"severity must be one of {', '.join(SEVERITIES)}")
    cf = comment.get("cited_facts")
    if not isinstance(cf, list) or not all(isinstance(x, str) for x in cf):
        problems.append("cited_facts must be a list of fact ids")
    conf = comment.get("confidence")
    if not isinstance(conf, (int, float)) or isinstance(conf, bool) or not 0 <= conf <= 1:
        problems.append("confidence must be a number from 0 to 1")
    return problems


def check_comment(comment: Any, pack: Any) -> CheckResult:
    problems = check_schema(comment)
    if problems:
        return CheckResult("fail_schema", problems)
    facts = _facts(pack)
    inline = [i for k in TEXT_FIELDS for i in cited_ids(comment[k])]
    all_ids = list(dict.fromkeys(inline + comment["cited_facts"]))
    bad = [i for i in all_ids if i not in facts]
    if bad:
        return CheckResult("fail_bad_fact_id", [f"fact id {i} is not in the context pack" for i in bad], cited=all_ids)

    checked = 0
    every = [facts[i] for i in all_ids]

    def ok(w: Written, local: list[dict]) -> bool:
        return any(matches(w, f) or _in_fact_text(w, f) for f in local + every)

    for k in BODY_FIELDS:
        for sentence in _sentences(comment[k]):
            local = [facts[i] for i in cited_ids(sentence)]
            for w in numbers(sentence):
                checked += 1
                if not ok(w, local):
                    problems.append(f"{k}: '{w.text}' does not match any fact the comment cites: {sentence[:120]!r}")
    for w in numbers(comment["title"]):
        checked += 1
        if not ok(w, []):
            problems.append(f"title: '{w.text}' does not match any cited fact")
    status = "fail_uncited_number" if problems else "pass"
    return CheckResult(status, problems, checked, all_ids)
