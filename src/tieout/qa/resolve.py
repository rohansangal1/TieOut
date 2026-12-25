"""Match a question's words to exact graph nodes. Plain code, no model.

A `Plan` is the small form a question is turned into: what kind of question, and the words used for the
company, the line item, the year, the version. `resolve` finds the node those words mean. It never picks
between two cells that fit equally well: it returns `ask` with the options, because a confident answer about
the wrong cell is the worst outcome. What it assumed (the latest version, the closest label) goes in `notes`,
which the reader sees.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from tieout.qa.firm import Firm
from tieout.review.citations import Written, matches, numbers
from tieout.review.context import _unit

TYPES = ("lineage", "impact", "why_held", "approval", "unsupported")
# 2025Q3, Q3 2025, Q3'25, Q3 | 3Q25, 3Q2025
QUARTERS = (
    re.compile(r"^(?P<y>20\d\d)?[\s-]*Q(?P<q>[1-4])[\s'’-]*(?:FY)?(?P<y2>20\d\d|\d\d)?$", re.I),
    re.compile(r"^(?P<q>[1-4])Q[\s'’-]*(?P<y>20\d\d|\d\d)?$", re.I),
)
CELL = re.compile(r"^'?([^!']+)'?!\$?([A-Z]{1,3})\$?(\d+)$", re.I)
PERIOD = re.compile(r"(?<![a-z\d])(?:years?|yr|y|fy)?\s*(\d{4}|\d{1,2})(?!\d)", re.I)
# words that say nothing about which row is meant
FILLER = set("the a an of in on for our and to number figure value assumption assumptions rate input cell line".split())
# words about the question rather than the line: "share count source", "TP bridge", "LTG assumption"
NOISE = set("source bridge build check that come comes from is this model used assumption assumptions input".split())
LABEL_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
IN_ITEM_YEAR = re.compile(r"\b(?:forecast\s+)?(?:years?|yr|y|fy)\s*(\d{4}|\d{1,2})e?\b", re.I)
COMPANY_FILLER = {"the", "inc", "corp", "corporation", "co", "company", "ltd", "plc", "llc", "group", "holdings"}
# how people say it -> how models label it; whole phrase only
SYNONYMS = {
    "pt": "target price",
    "tp": "target price",
    "intrinsic value": "target price",
    "tv": "terminal value",
    "ltg": "terminal growth",
    "long term growth": "terminal growth",
    "eurusd": "fx rate",
    "topline": "revenue",
    "top line": "revenue",
    "sales": "revenue",
    "discount rate": "wacc",
    "cost of capital": "wacc",
    "weighted average cost of capital": "wacc",
    "fair value": "target price",
    "price target": "target price",
    "target": "target price",
    "ev": "enterprise value",
    "fcf": "free cash flow",
    "ebit": "operating income",
    "d&a": "depreciation and amortization",
    "exchange rate": "fx rate",
    "share price": "current share price",
    "share count": "diluted shares",
}


@dataclass
class Plan:
    type: str
    company: str | None = None  # name or ticker, as written
    item: str | None = None  # the line item, as written
    sheet: str | None = None
    year: str | int | None = None  # "5" for forecast year 5, or a calendar year
    version: int | str | None = None  # a number, or "previous" or "first"
    quarter: str | None = None  # "2025Q3", "3Q25", "Q3'25", just "Q3", or "previous"


@dataclass
class Resolved:
    outcome: str  # found | ask | not_in_files | unsupported
    ticker: str | None = None
    subject: str | None = None  # the cell, for lineage and impact
    quarter: str | None = None  # for why_held
    options: list[str] = field(default_factory=list)  # node ids, or quarters, to choose from
    message: str = ""  # for ask and not_in_files: what is missing or unclear
    notes: list[str] = field(default_factory=list)  # assumptions the reader should see


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9&]+", text.lower())


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _phrase(text: str, drop_noise: bool = False) -> str:
    """A label or line item in comparable form: no units in brackets, no filler, synonyms applied. `drop_noise` is
    for the question's words only: "cash from operations" and a row "Cash used in operations" are not the same."""
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"(?i)\bus equity\b", " ", text)  # "ABC US Equity" is how a ticker is written on a terminal
    words = _tokens(text)
    plain = " ".join(w for w in words if w not in ("the", "a", "an", "our"))
    if drop_noise and plain not in SYNONYMS:
        words = [w for w in words if w not in NOISE]
        plain = " ".join(w for w in words if w not in ("the", "a", "an", "our"))
    if plain in SYNONYMS:
        words = _tokens(SYNONYMS[plain])
    return " ".join(_stem(w) for w in words if w not in FILLER)


def find_company(firm: Firm, text: str) -> list[str]:
    """Tickers the words could mean: ticker first, then every word given appearing in the company's name."""
    words = [w for w in _tokens(text) if w not in COMPANY_FILLER]
    by_ticker = [t for t in firm.companies if t.lower() in words]
    if by_ticker:
        return sorted(by_ticker)
    return sorted(
        t for t, name in firm.companies.items() if name and words and set(words) <= set(_tokens(name.replace(".", "")))
    )


def _same_quarter(asked: str, quarters: list[str]) -> list[str]:
    m = next((m for pattern in QUARTERS if (m := pattern.match(asked.strip()))), None)
    if not m:
        return []
    year = m.group("y") or m.groupdict().get("y2") or ""
    year = f"20{year}" if len(year) == 2 else year
    return [q for q in quarters if q.endswith(f"Q{m.group('q')}") and q.startswith(year)]


def _period(text: Any) -> int | None:
    m = PERIOD.search(str(text or ""))
    return int(m.group(1)) if m else None


def _origin(firm: Firm, cell: str) -> str:
    """Follow plain references (=Inputs!C10) back to the cell that holds the number."""
    seen = {cell}
    while True:
        n = firm.ix.nodes[cell]
        deps = firm.ix.out[cell].get("DEPENDS_ON", [])
        plain = re.fullmatch(r"=\+?(?:'[^']+'!|[\w.]+!)?\$?[A-Z]{1,3}\$?\d+", n.get("formula") or "")
        if not plain or len(deps) != 1 or deps[0] in seen or firm.ix.nodes.get(deps[0], {}).get("label") != "Cell":
            return cell
        cell = deps[0]
        seen.add(cell)


def quoted_numbers(text: str) -> list[Written]:
    """Amounts someone quotes from a file: "$112.25", "46.6%", "1,250.5". Not "year 5" or "v3"."""
    return [w for w in numbers(text) if w.kind in ("money", "pct") or w.decimals or "," in w.text]


def precise(w: Written) -> bool:
    """Enough digits to look a number up by: "$112.25" is, "5%" or "$250" would match unrelated cells."""
    digits = re.sub(r"[^\d.]", "", w.text)
    return len((digits.replace(".", "") if "." in digits else digits.rstrip("0")).lstrip("0")) >= 3


def _only_a_number(item: str) -> list[Written]:
    """The quoted numbers, if the item says nothing else."""
    quoted = quoted_numbers(item)
    for w in quoted:
        item = item.replace(w.text, " ")
    return [] if _phrase(item, drop_noise=True) else quoted


def _label_years(name: str) -> set[int]:
    """Years a row's own label names ("FY2024 revenue", "Year 1 capex"), as two digits."""
    return {int(y) % 100 for y in LABEL_YEAR.findall(name) + IN_ITEM_YEAR.findall(name)}


def shows(n: dict, w: Written) -> bool:
    """Would this cell be read as the number `w`?"""
    unit = _unit({"format": n.get("format"), "label": n.get("name"), "value": n.get("value")})
    return matches(w, {"value": n.get("value"), "unit": unit})


def _working(firm: Firm, nodes: list[dict]) -> list[dict]:
    """Those on the working model's tabs, not on hidden or abandoned ones; all of them if there is no such tab."""
    shown = [n for n in nodes if firm.sheet_id(n["id"]) not in firm.hidden]
    return [n for n in shown if firm.sheet_id(n["id"]) in firm.linked] or shown or nodes


def find_cells(firm: Firm, model: str, plan: Plan) -> tuple[list[str], list[str], str]:
    """(cells, notes, why not) for a line item in one model version ("QNTC:v4")."""
    cells, notes = firm.cells[model], []
    address = plan.item.strip()
    if plan.sheet and re.fullmatch(r"\$?[A-Z]{1,3}\$?\d+", address, re.I):  # "C16" and "the valuation tab"
        address = f"{re.sub(r'(?i)^the | (?:tab|sheet)$', '', plan.sheet.strip())}!{address}"
    if m := CELL.match(address):  # an address: "Valuation!C16"
        want = f"{m.group(1)}!{m.group(2)}{m.group(3)}".lower()
        hits = [n["id"] for n in cells if n["id"].split(":", 3)[3].lower() == want]
        return hits, [], "" if hits else f"there is no number in {plan.item}"
    if plan.sheet:
        sheets = {n["sheet"] for n in cells}
        words = {_stem(w) for w in _tokens(plan.sheet) if w not in ("tab", "sheet", "the")}
        by_words = {s: {_stem(w) for w in _tokens(s)} for s in sheets}
        named = {s for s, w in by_words.items() if w == words} or {s for s, w in by_words.items() if words & w}
        if not named:
            return [], [], f"there is no sheet called {plan.sheet!r}"
        cells = [n for n in cells if n["sheet"] in named]
    item, year_said = plan.item, plan.year
    if m := IN_ITEM_YEAR.search(item):  # "year 3 operating margin"
        item, year_said = IN_ITEM_YEAR.sub(" ", item), year_said or m.group(1)
    quoted = quoted_numbers(item)
    for w in quoted:
        item = item.replace(w.text, " ")
    bare = set(_phrase(item, drop_noise=True).split())
    by_value = bool(quoted) and not bare  # "$112.25": only the number is known
    if by_value:
        cells = [n for n in cells if n.get("name") and n["name"].lower() != "year" and shows(n, quoted[0])]
        if not cells:
            return [], [], f"no number shows as {quoted[0].text}"
        notes.append(f"Looked for the number {quoted[0].text}, because the question names no line.")
    elif not bare:
        return [], [], f"{plan.item!r} does not say which line is meant"
    exact = set(_phrase(item).split())
    for asked in (exact,) if exact == bare else (exact, bare):  # the words as given first
        scored = []
        for n in cells:
            name = n.get("name") or ""
            label = set(_phrase(name).split())
            if by_value or (asked and asked <= label):
                # "Revenue, reported" is a kind of revenue; "Revenue growth" is something else
                variant = asked != label and set(_phrase(name.split(",")[0]).split()) == asked
                scored.append((0 if by_value else 0.5 if variant else len(label - asked), n))
        if scored:
            break
    if year_said is not None and scored:  # "FY2023 revenue" is not the row "FY2024 revenue"
        want = (_period(year_said) or 0) % 100
        right_year = [(s, n) for s, n in scored if want in (_label_years(n.get("name") or "") or {want})]
        if not right_year:
            have = ", ".join(sorted({n["name"] for _, n in scored}))
            return [], notes, f"{plan.item!r} has no line for {year_said} (lines: {have})"
        scored = right_year
    if not scored:
        return [], [], f"no line is labelled like {plan.item!r}"
    if year_said is not None:
        # "revenue in year 4": a cell with that year beats an undated one whose label happens to be closer. The year
        # can be in the label ("FY2024 revenue"), but only if the rest of the label is the line asked for ("FY2024
        # revenue growth" is not) and the row is not on an abandoned tab
        current = {n["id"] for n in _working(firm, [n for _, n in scored])}

        def has_year(n: dict) -> bool:
            column, year = _period(n.get("column_header")), _period(year_said)
            if column is not None or year is None:
                return column == year
            name = (n.get("name") or "").split(",")[0]
            line = set(_phrase(LABEL_YEAR.sub(" ", IN_ITEM_YEAR.sub(" ", name))).split())
            return want in _label_years(name) and line == asked and n["id"] in current

        dated = [(s, n) for s, n in scored if has_year(n)]
        scored = dated or scored
    best = min(s for s, _ in scored)
    hits = [n for s, n in scored if s == best]
    labels = sorted({n["name"] for n in hits})
    if best and {_phrase(x) for x in labels} == {_phrase(plan.item)}:
        pass  # "FY2024 revenue" is the row's whole name; only its year was set aside above
    elif best:
        notes.append(f"No line is called exactly {plan.item!r}; used the closest: {', '.join(labels)}.")
    elif asked != exact and not by_value:
        notes.append(f"{plan.item!r} was read as the line {hits[0]['name']!r}.")

    if year_said is not None:
        year = _period(year_said)
        dated = [n for n in hits if n.get("column_header") and _period(n["column_header"]) is not None]
        if dated:
            hits = [n for n in dated if _period(n["column_header"]) == year]
            if not hits:
                have = ", ".join(sorted({n["column_header"] for n in dated}))
                return [], notes, f"{plan.item!r} has no column for {year_said} (columns: {have})"
        elif not _label_years(hits[0]["name"]):
            notes.append(f"{hits[0]['name']} is one number for all years, not one per year.")
    # an abandoned copy of the model on its own tab, or a hidden tab, loses to the working model
    if len(hits) > 1:
        working = _working(firm, hits)
        if left_out := sorted({n["sheet"] for n in hits} - {n["sheet"] for n in working}):
            notes.append(
                f"Another {hits[0]['name']!r} on {', '.join(left_out)} was ignored: nothing links to that tab."
            )
        hits = working
    ids = [n["id"] for n in hits]
    # cells that only repeat one another (=Inputs!C10) are one number, not a choice
    if len(ids) > 1 and len(origins := {_origin(firm, i) for i in ids}) == 1:
        ids = [o] if (o := origins.pop()) in ids else ids[:1]
    return ids, notes, ""


def _version(firm: Firm, ticker: str, plan: Plan) -> tuple[int | None, Resolved | None, list[str]]:
    versions = firm.versions.get(ticker, {})
    have = ", ".join(f"v{v} ({n.get('quarter') or 'no quarter'})" for v, n in sorted(versions.items()))
    if not versions:
        return None, Resolved("not_in_files", ticker, message=f"there is no model for {ticker}"), []
    if plan.version in ("previous", "first"):
        ordered = sorted(versions)
        if plan.version == "previous" and len(ordered) < 2:
            why = f"there is only one version of the {ticker} model"
            return None, Resolved("not_in_files", ticker, message=why), []
        v = ordered[-2] if plan.version == "previous" else ordered[0]
        return v, None, [f"The {plan.version} version of the {ticker} model is v{v} ({versions[v].get('quarter')})."]
    if plan.version is not None:
        if plan.version in versions:
            return plan.version, None, []
        why = f"there is no v{plan.version} of the {ticker} model (there are: {have})"
        return None, Resolved("not_in_files", ticker, message=why), []
    if plan.quarter:
        on_file = sorted({n["quarter"] for n in versions.values() if n.get("quarter")})
        # a quarter can have several versions, so "last quarter" is not always the version before the latest
        quarters = on_file[-2:-1] if plan.quarter == "previous" else _same_quarter(plan.quarter, on_file)
        if len(quarters) > 1:
            return None, Resolved("ask", ticker, options=quarters, message=f"which {plan.quarter}?"), []
        if not quarters:
            when = "the quarter before the latest" if plan.quarter == "previous" else plan.quarter
            why = f"there is no {ticker} model for {when} (there are: {have})"
            return None, Resolved("not_in_files", ticker, message=why), []
        v = max(v for v, n in versions.items() if n.get("quarter") == quarters[0])
        said = f"Last quarter was read as {quarters[0]}, which" if plan.quarter == "previous" else plan.quarter
        return v, None, [f"{said} is v{v} of the {ticker} model."]
    v = max(versions)
    return v, None, [f"No version was given, so this uses the latest, v{v} ({versions[v].get('quarter')})."]


def resolve(firm: Firm, plan: Plan) -> Resolved:
    if plan.type not in TYPES or plan.type == "unsupported":
        return Resolved("unsupported")
    ticker = None
    if plan.company:
        found = find_company(firm, plan.company)
        if not found:
            return Resolved("not_in_files", message=f"no company called {plan.company!r}")
        if len(found) > 1:
            return Resolved(
                "ask", options=[f"company:{t}" for t in found], message=f"which company is {plan.company!r}?"
            )
        ticker = found[0]
    if plan.type == "approval":
        return Resolved("found", ticker)
    if ticker is None:
        return Resolved("ask", options=[f"company:{t}" for t in sorted(firm.companies)], message="which company?")

    if plan.type == "why_held":
        if not firm.quarters:
            return Resolved("not_in_files", ticker, message="there are no recorded positions")
        if not plan.quarter:
            q = firm.quarters[-1]
            return Resolved("found", ticker, quarter=q, notes=[f"As of {q}, the latest quarter with positions."])
        if plan.quarter == "previous" and len(firm.quarters) > 1:
            q = firm.quarters[-2]
            return Resolved("found", ticker, quarter=q, notes=[f"Last quarter was read as {q}, one before the latest."])
        quarters = _same_quarter(plan.quarter, firm.quarters)
        if len(quarters) > 1:
            return Resolved("ask", ticker, options=quarters, message=f"which {plan.quarter}?")
        if not quarters:
            return Resolved("not_in_files", ticker, message=f"there are no positions for {plan.quarter}")
        return Resolved("found", ticker, quarter=quarters[0])

    only = _only_a_number(plan.item or "")
    if not plan.item or (only and not precise(only[0])):  # "5%" fits too many unrelated cells to look up
        return Resolved("ask", ticker, message=f"which number in the {ticker} model?")
    version, problem, notes = _version(firm, ticker, plan)
    if problem:
        return problem
    ids, more, why_not = find_cells(firm, f"{ticker}:v{version}", plan)
    notes += more
    if not ids:
        return Resolved("not_in_files", ticker, message=f"in the {ticker} model v{version}, {why_not}", notes=notes)
    if len(ids) > 1:
        return Resolved("ask", ticker, options=sorted(ids), message=f"which {plan.item!r}?", notes=notes)
    return Resolved("found", ticker, subject=ids[0], notes=notes)
