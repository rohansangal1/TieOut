"""Check a worded answer against its fact pack: every number and every identifier must come from a cited fact.

Product code, no model. Stricter than review/citations.py, which skips identifiers because a review comment is
already tied to one cell. In Q&A the identifier is often the whole answer ("trade 12", "v3", "2025Q3"), so
naming the wrong one is as bad as a wrong number.

Rules:
1. The answer has text and a list of cited facts, and every fact id exists in the pack.
2. It cites at least one fact in the text.
3. Every number matches a fact, within the rounding it is written with (as in review/citations.py). A dollar sign
   is accepted only on amounts the file shows in dollars: enterprise value 22,888 is in USD millions, so
   "$22,888" is wrong and "$22.9 billion" is right.
4. Every identifier appears in a fact: trade numbers, dates, quarters, versions, forecast years, cells, file
   names, tickers and company names.
5. For 3 and 4, a sentence that cites facts must be supported by those facts: "trade 12 [F3]" fails when F3 is
   about trade 14, even if trade 12 is cited elsewhere. Only the ticker and company asked about are free.
   A sentence with no citation may use any fact cited in the text, and the notes code attached to the pack
   ("this uses the latest, v4").

Not checked: whether the words around a correct number are true. "Trimmed because upside fell" passes even if the
recorded reason was position size.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from tieout.qa.facts import QAPack
from tieout.review.citations import (
    FACT_REF,
    Written,
    _in_fact_text,
    _sentences,
    _tolerance,
    cited_ids,
    matches,
    numbers,
)

MONTHS = "january february march april may june july august september october november december".split()
_MONTH = (
    r"(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
# "trades 12, 13 and 14", but not the 500 of "trade 12 and 500 shares"
_MORE = r"(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)#?\d+(?![\d,.]*\d|\s*%|\s+shares))*"
# finance words in capitals that are not tickers
ACRONYMS = set(
    "A AI AND API CAPEX CSV DCF EBIT EBITDA EPS EUR EV FCF FX FY GBP IC ID IR JPY LP LTG NAV NO NOPAT NOT OK P PDF PM "
    "PT PV Q Q&A SEC SUM TP TV UK US USD WACC YOY I".split()
)
# tickers and first words of company names that are also everyday words: these count only as written in full
WORDS = set(
    "a all an any are be best big can car cat cost day fast first for fun gap general go good has hd home "
    "international it key life low main man met national new next now on one open or out pay play real run see so "
    "target the trade true united us well".split()
)
# Order matters: each match is blanked out before the next pattern runs, so "2025-10-05" is not also a year.
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("file", re.compile(r"[\w./\\-]+(?: [\w()'-]+){0,4}?\.(?:xlsx|xlsm|xls|md|csv|jsonl?|pdf)\b", re.I)),
    ("cell", re.compile(r"(?:'(?P<qs>[^'\n]+)'|\b(?P<s>[A-Za-z_][\w.]*))!\$?(?P<c>[A-Z]{1,3})\$?(?P<r>\d+)\b")),
    ("date", re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b")),
    ("date", re.compile(rf"\b{_MONTH}\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})\b", re.I)),
    ("date", re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH},?\s+(?P<y>\d{{4}})\b", re.I)),
    ("month", re.compile(rf"\b{_MONTH}\s+(?P<y>\d{{4}})\b", re.I)),
    ("month", re.compile(rf"\b{_MONTH}\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b(?![%.,]\d)", re.I)),
    ("date", re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b")),  # day and month order is unclear: never accepted
    ("quarter", re.compile(r"\b(?P<y>20\d\d)\s*-?\s*Q(?P<q>[1-4])\b", re.I)),
    ("quarter", re.compile(r"\bQ(?P<q>[1-4])(?:\s*(?:of\s+)?(?:FY)?(?P<y>20\d\d)|\s*['’](?P<y2>\d\d))?\b", re.I)),
    ("quarter", re.compile(r"\b(?P<q>[1-4])Q\s*(?P<y>20\d\d|\d\d)\b", re.I)),
    ("quarter", re.compile(r"\b(?P<w>first|second|third|fourth) quarter(?:\s+(?:of\s+)?(?P<y>20\d\d))?", re.I)),
    ("version", re.compile(r"\b(?:v|version\s+)(?P<n>\d+)\b", re.I)),
    ("trade", re.compile(rf"\btrades?\s+(?:(?:id|number|no\.?)\s+)?#?(?P<list>\d+{_MORE})\b", re.I)),
    ("period", re.compile(r"\b(?:forecast\s+)?year\s+(?P<n>\d{1,2})\b|\bY(?P<n2>\d{1,2})E?\b", re.I)),
    ("year", re.compile(r"\b(?:FY\s*)?(?P<y>(?:19|20)\d\d)[AE]?\b(?![.,]\d|\s*%|\s+shares)")),
    ("cell", re.compile(r"\b\$?(?P<c>[A-Z]{1,3})\$?(?P<r>\d+)\b")),  # C16 with no sheet
]  # fmt: skip
# "Forecast!D16:H16": both ends are on Forecast
CELL_RANGE = re.compile(r"('[^'\n]+'!|\b[A-Za-z_][\w.]*!)(\$?[A-Z]{1,3}\$?\d+):(\$?[A-Z]{1,3}\$?\d+)\b")
QUARTER_WORDS = {"first": "1", "second": "2", "third": "3", "fourth": "4"}


@dataclass
class AnswerCheck:
    status: str  # pass | fail_schema | fail_bad_fact_id | fail_no_citation | fail_unsupported
    problems: list[str] = field(default_factory=list)
    checked: int = 0  # numbers and identifiers looked at
    cited: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def to_dict(self) -> dict:
        return asdict(self)


def _normal(kind: str, m: re.Match) -> list[str]:
    g = {k: v for k, v in m.groupdict().items() if v is not None}
    if kind == "file":
        return [m.group(0).strip().lower()]
    if kind == "cell":
        ref = f"{g['c'].upper()}{g['r']}"
        sheet = (g.get("qs") or g.get("s") or "").rsplit("]", 1)[-1]  # '[feed.xlsx]Prices'!B4 is on Prices
        return [f"{sheet.lower()}!{ref}" if sheet else ref]
    if kind in ("date", "month"):
        month = g.get("m") or (f"{[x[:3] for x in MONTHS].index(g['mon'][:3].lower()) + 1:02d}" if "mon" in g else "??")
        if kind == "month":
            return [f"{g['y']}-{month}" if "y" in g else f"-{month}-{int(g['d']):02d}"]
        return [f"{g['y']}-{month}-{int(g['d']):02d}" if "y" in g else m.group(0)]
    if kind == "quarter":
        year = g.get("y") or g.get("y2") or ""
        return [f"{'20' + year if len(year) == 2 else year}Q{g.get('q') or QUARTER_WORDS[g['w'].lower()]}"]
    if kind == "trade":
        return re.findall(r"\d+", g["list"])
    return [g.get("y") or str(int(g.get("n") or g["n2"]))]


def identifiers(text: str) -> tuple[list[tuple[str, str, str]], str]:
    """([(kind, normal form, as written)], the text with them blanked out)."""
    out = []
    text = CELL_RANGE.sub(r"\1\2:\1\3", text)
    for kind, pattern in PATTERNS:

        def take(m: re.Match, kind: str = kind) -> str:
            out.extend((kind, value, m.group(0).strip()) for value in _normal(kind, m))
            return " ; "  # keeps words on either side apart

        text = pattern.sub(take, text)
    return out, text


def _strings(fact: dict) -> str:
    value = fact.get("value") if isinstance(fact.get("value"), str) else ""
    return "\n".join(str(x) for x in (fact.get("text"), value, fact.get("source")) if x)


def _supported(facts: Iterable[dict], extra: str = "") -> dict[str, set[str]]:
    """Every identifier the facts state, in normal form, by kind."""
    have: dict[str, set[str]] = {k: set() for k, _ in PATTERNS} | {"caps": set()}
    texts = [extra]
    for f in facts:
        texts.append(_strings(f))
        node = f.get("node") or ""
        if node.startswith("cell:"):
            _, ticker, version, ref = node.split(":", 3)
            have["caps"].add(ticker)
            have["version"].add(version[1:])
            # "=C14/C15" in a cell on Valuation means Valuation!C14 and Valuation!C15
            here = ref.lower().rsplit("!", 1)[0]
            have["cell"] |= {f"{here}!{c}" for k, c, _ in identifiers(_strings(f))[0] if k == "cell" and "!" not in c}
            have["cell"] |= {ref.lower().rsplit("!", 1)[0] + "!" + ref.rsplit("!", 1)[1], ref.rsplit("!", 1)[1]}
        elif node.startswith("wbv:"):
            _, ticker, version = node.split(":")
            have["caps"].add(ticker)
            have["version"].add(version[1:])
        elif node.startswith(("position:", "company:")):
            have["caps"].add(node.split(":")[1])
        elif node.startswith("trade:"):
            have["trade"].add(node.split(":")[1])
        source = str(f.get("source") or "")
        # "Valuation!C16@model.xlsx": the file, with and without its folder
        path = source.rsplit("@", 1)[-1].lower()
        have["file"] |= {path, path.rsplit("/", 1)[-1]}
        # "the 2025Q3 committee note" for documents/committee_notes/2025Q3_committee.md
        have["quarter"] |= {q.upper() for q in re.findall(r"(?<!\d)20\d\dq[1-4](?!\d)", path)}
    for text in texts:
        found, _ = identifiers(text)
        for kind, value, _ in found:
            have[kind].add(value)
        have["caps"] |= set(re.findall(r"\b[A-Z][A-Z.]{1,5}\b", text))
    have["month"] |= {d[:7] for d in have["date"]} | {d[4:] for d in have["date"]}
    have["year"] |= {d[:4] for d in have["date"] | have["quarter"] | have["month"] if d[:4].isdigit()}
    have["quarter"] |= {q[-2:] for q in have["quarter"]}  # "Q3" for a cited 2025Q3
    have["cell"] |= {c.rsplit("!", 1)[-1] for c in have["cell"]}
    return have


def tidy(text: str) -> str:
    """Put an id written after the full stop back inside its sentence: "It is 5%. [F1]" -> "It is 5% [F1]."
    Left alone when ids come first ("[F1] It is 5%. [F2] Equity..."), and after "Inc." in mid-sentence."""
    ref = FACT_REF.pattern.replace("(F", "(?:F", 1)
    if re.search(rf"^[\s\-*•\d.)]*(?:{ref}\s*)+[^\s\[]", text, re.M):
        return text.strip()

    def move(m: re.Match) -> str:
        if text[m.end() :].lstrip()[:1].islower():
            return m.group(0)
        gap = re.search(r"\s*$", m.group(2)).group(0)
        return f" {m.group(2).strip()}{m.group(1)}{gap}"

    return re.sub(rf"([.!?])\s*((?:{ref}\s*)+)(?=\s|\S|$)", move, text).strip()


def _number_ok(w: Written, fact: dict) -> bool:
    if w.kind == "money" and w.scale == 1.0 and fact.get("unit") in ("number", "count"):
        return False  # "$22,888" for a number the file does not show in dollars
    if w.scale != 1.0 and fact.get("unit") != "number":
        # Only a number with no unit may be in millions (22,888 for $22.9 billion). A price of $82.42 is not
        # "$82.42 million", but "$24.9 million" is a fair rounding of the $24,939,622.54 in a fact's text.
        value = fact.get("value")
        amounts = [value] if fact.get("unit") in ("usd", "count") and isinstance(value, (int, float)) else []
        amounts += [n.value * n.scale for n in numbers(_strings(fact)) if n.kind == w.kind]
        return any(abs(abs(w.value * w.scale) - abs(a)) <= _tolerance(w) for a in amounts)
    return matches(w, fact) or _in_fact_text(w, fact)


def _mentioned(ticker: str, name: str | None, text: str) -> str | None:
    """The company as the text names it, in any capitals: "nwap" and "northwind" are Northwind too. Tickers in
    capitals are read separately."""
    said = [ticker.lower()] if ticker.lower() not in WORDS else []
    if name:
        first = name.split()[0]
        said += [name, *([first] if first.lower() not in WORDS else [])]
    for s in said:
        for m in re.finditer(rf"\b{re.escape(s)}(?!\w)", text, re.I):
            if m.group(0) != ticker:
                return m.group(0)
    return None


def check_answer(answer: Any, pack: QAPack | dict, companies: dict[str, str | None] | None = None) -> AnswerCheck:
    """`answer` is {"answer": text, "cited_facts": [ids]}. `companies` (ticker -> name) lets a wrong company
    name be caught as well as a wrong ticker."""
    pack = pack if isinstance(pack, dict) else pack.to_dict()
    text = answer.get("answer") if isinstance(answer, dict) else None
    listed = answer.get("cited_facts") if isinstance(answer, dict) else None
    if not isinstance(text, str) or not text.strip():
        return AnswerCheck("fail_schema", ["missing or empty field: answer"])
    if not isinstance(listed, list) or not all(isinstance(x, str) for x in listed):
        return AnswerCheck("fail_schema", ["cited_facts must be a list of fact ids"])
    facts = {f["id"]: f for f in pack["facts"]}
    inline = cited_ids(text)
    ids = list(dict.fromkeys(inline + listed))
    if bad := [i for i in ids if i not in facts]:
        return AnswerCheck("fail_bad_fact_id", [f"fact id {i} is not in the fact pack" for i in bad], cited=ids)
    if not inline:
        return AnswerCheck("fail_no_citation", ["the text cites no fact, such as [F1]"], cited=ids)

    # only facts cited in the text count: an id that is merely listed says nothing about which claim it supports
    cited = [facts[i] for i in dict.fromkeys(inline)]
    about = _supported(f for f in pack["facts"] if f.get("role") == "subject")["caps"]
    if re.match(r"(?:cell|position|company):", pack.get("subject") or ""):
        about.add(pack["subject"].split(":")[1])
    notes = "\n".join(pack.get("notes") or [])
    stated = "\n".join([notes, *(_strings(f) for f in pack["facts"] if f.get("role") == "subject")])
    quarter_of = re.findall(r"\bv(\d+) \((20\d\dQ[1-4])\)", stated)
    problems, checked = [], 0
    for sentence in _sentences(text):
        here = [facts[i] for i in cited_ids(sentence)]
        allowed = here or cited
        have = _supported(allowed, "" if here else notes)
        have["caps"] |= about
        # "v4 (2025Q4)": if the cited fact is about v4, and the pack says v4 is the 2025Q4 model
        have["quarter"] |= {q for v, q in quarter_of if v in have["version"]}
        # take the right file names out first: names can hold spaces, so the general pattern cannot tell where
        # one starts in "Valuation!C16 of QNTC model v4.xlsx"
        files = sorted((f for f in have["file"] if "." in f), key=len, reverse=True)
        sentence_left = FACT_REF.sub(" ", sentence)
        for f in files:
            sentence_left, n = re.subn(rf"(?<![\w./\\-]){re.escape(f)}(?!\w)", " ; ", sentence_left, flags=re.I)
            checked += n
        found, rest = identifiers(sentence_left)
        where = "the facts cited in this sentence" if here else "any cited fact"
        for kind, value, written in found:
            checked += 1
            if value not in have[kind]:
                problems.append(f"{kind} '{written}' is not in {where}: {sentence[:120]!r}")
        for word in dict.fromkeys(re.findall(r"\b[A-Z][A-Z.]{1,5}\b", rest)):
            word = word.rstrip(".")
            if word in ACRONYMS and word not in (companies or {}):
                continue
            checked += 1
            if word not in have["caps"]:
                problems.append(f"'{word}' is not in {where}: {sentence[:120]!r}")
        for ticker, name in (companies or {}).items():
            said = _mentioned(ticker, name, rest)
            if said:
                checked += 1
                known = "\n".join(_strings(f) for f in allowed)
                if ticker not in have["caps"] and not (name and name in known):
                    problems.append(f"company '{said}' is not in {where}: {sentence[:120]!r}")
        for w in numbers(rest):
            checked += 1
            if not any(_number_ok(w, f) for f in allowed):
                problems.append(f"number '{w.text}' is not in {where}: {sentence[:120]!r}")
    return AnswerCheck("fail_unsupported" if problems else "pass", problems, checked, ids)
