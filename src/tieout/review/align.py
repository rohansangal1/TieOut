"""Match the rows and columns of two versions of a workbook, so an inserted row is not read as a change.

Cells used to be compared by address. One row inserted near the top of a sheet then moves every cell
below it, and the diff compares each cell with its old neighbour: formulas seem to have become typed
numbers and the reviewer raises false errors. This module works out which old row and column each new
one corresponds to, and rewrites an old formula as Excel would have after the insertion, so that only
real edits are left.

How rows are matched, per sheet (columns work the same way):
1. Each non-empty row gets a signature: its texts (labels, headers), dates and years.
2. Equal rows at the start and end are paired, then rows whose signature occurs exactly once on both
   sides, in order (the "patience" method some code diffs use), then the same again inside each gap.
3. What is left in a gap is paired one to one if the gap has the same size on both sides (a renamed
   label), otherwise by similarity. A row that still has no partner was added or removed.

Before that, rows that occur once on both sides but in another order were cut and pasted: they are
paired first and left out of the steps above. Moved rows whose labels repeat are not recognised.

A sheet that exists under one name only is paired with one on the other side that has mostly the same
content (`renamed_sheets`). A tab deleted and replaced by a similar one therefore also counts as renamed;
its differences are still listed.

Labels can mislead, so each result is checked against the sheet's formulas and dropped if comparing by
address explains the sheet better (`_best_layout`). If nothing moved, cells are compared by address.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils.cell import column_index_from_string, get_column_letter

MIN_SIMILARITY = 0.6  # how alike two labels must be to pair rows in a gap of unequal size
MIN_SHEET_OVERLAP = 0.6  # share of content two differently named sheets must have in common
MAX_LAYOUT_PASSES = 3
MAX_GAP_PRODUCT = 40_000  # largest gap (old rows x new rows) compared by similarity
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
ADDR = re.compile(r"([A-Z]+)(\d+)$")
PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
QUOTED = re.compile(r"'([A-Za-z0-9_.]+)'!")
ENDPOINT = re.compile(r"(\$?)([A-Z]{1,3})?(\$?)(\d+)?$")

Signature = tuple


@dataclass
class AxisMap:
    """Old position -> new position along one axis of one sheet."""

    pairs: dict[int, int] = field(default_factory=dict)
    removed: list[int] = field(default_factory=list)  # old positions with no partner
    added: list[int] = field(default_factory=list)  # new positions with no partner

    relocated: list[int] = field(default_factory=list)  # old positions moved past others (cut and pasted)

    def __post_init__(self) -> None:
        self.moved = any(a != b for a, b in self.pairs.items())
        self._cut = sorted(self.relocated)
        self._stay = sorted(set(self.pairs) - set(self._cut))  # these keep their order
        self._gone = set(self.removed)

    def where(self, pos: int) -> int | None:
        """The new position of `pos`; None if it was removed. An empty row moves with the row above it."""
        if not self.moved:
            return pos
        if pos in self.pairs:
            return self.pairs[pos]
        if pos in self._gone:
            return None
        k = bisect_right(self._stay, pos)
        if k == 0:
            return pos
        anchor = self._stay[k - 1]
        return self.pairs[anchor] + pos - anchor

    def span(self, a: int, b: int) -> tuple[int, int] | None:
        """Where the range a..b is now; None if nothing of it is left.

        A removed end shrinks to the nearest kept position, as in Excel. A row that was moved out of the
        range no longer counts, and one that was only moved around inside it does.
        """
        if not self.moved:
            return a, b
        a, b = min(a, b), max(a, b)
        stay = self._stay[bisect_left(self._stay, a) : bisect_right(self._stay, b)]
        images = {self.pairs[p] for p in self._cut[bisect_left(self._cut, a) : bisect_right(self._cut, b)]}
        if not stay:
            if images:
                return min(images), max(images)
            ends = self.where(a), self.where(b)
            return None if None in ends else ends  # type: ignore[return-value]
        lo, hi = self.pairs[stay[0]], self.pairs[stay[-1]]
        if a not in self.pairs and a not in self._gone:  # the range starts or ends on an empty row
            lo = min(lo, self.where(a))
        if b not in self.pairs and b not in self._gone:
            hi = max(hi, self.where(b))
        while lo - 1 in images:
            lo -= 1
        while hi + 1 in images:
            hi += 1
        return lo, hi


@dataclass
class SheetMap:
    rows: AxisMap
    cols: AxisMap
    old_name: str
    new_name: str

    @property
    def renamed(self) -> bool:
        return self.old_name != self.new_name

    @property
    def changed(self) -> bool:
        return self.renamed or self.rows.moved or self.cols.moved


def _similarity(a: Signature, b: Signature) -> float:
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, " ".join(a), " ".join(b), autojunk=False).ratio()


def _by_similarity(a: list[Signature], b: list[Signature]) -> list[tuple[int, int]]:
    """The in-order pairing of two short lists with the highest total similarity."""
    n, m = len(a), len(b)
    if n * m > MAX_GAP_PRODUCT:
        return []
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    score = [[_similarity(x, y) for y in b] for x in a]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            pair = score[i][j] + best[i + 1][j + 1] if score[i][j] >= MIN_SIMILARITY else 0.0
            best[i][j] = max(pair, best[i + 1][j], best[i][j + 1])
    out, i, j = [], 0, 0
    while i < n and j < m:
        if score[i][j] >= MIN_SIMILARITY and best[i][j] == score[i][j] + best[i + 1][j + 1]:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def _increasing(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The longest run of pairs (sorted by first item) whose second items also increase."""
    tails: list[int] = []  # index into pairs of the smallest end of a run of each length
    back: list[int] = []
    ends: list[int] = []
    for k, (_, j) in enumerate(pairs):
        at = bisect_left(ends, j)
        back.append(tails[at - 1] if at else -1)
        tails[at : at + 1] = [k]
        ends[at : at + 1] = [j]
    out, k = [], tails[-1] if tails else -1
    while k >= 0:
        out.append(pairs[k])
        k = back[k]
    return out[::-1]


def match(a: list[Signature], b: list[Signature]) -> list[tuple[int, int]]:
    """Pairs of positions (i in a, j in b), increasing in both."""
    out: list[tuple[int, int]] = []
    todo = [(0, len(a), 0, len(b))]
    while todo:
        i1, i2, j1, j2 = todo.pop()
        while i1 < i2 and j1 < j2 and a[i1] == b[j1]:
            out.append((i1, j1))
            i1, j1 = i1 + 1, j1 + 1
        while i1 < i2 and j1 < j2 and a[i2 - 1] == b[j2 - 1]:
            i2, j2 = i2 - 1, j2 - 1
            out.append((i2, j2))
        if i1 == i2 or j1 == j2:
            continue
        ca, cb = Counter(a[i1:i2]), Counter(b[j1:j2])
        at = {s: j for j, s in enumerate(b[j1:j2], j1) if s and cb[s] == 1}
        anchors = _increasing([(i, at[a[i]]) for i in range(i1, i2) if ca[a[i]] == 1 and a[i] in at])
        if anchors:
            pi, pj = i1, j1
            for i, j in [*anchors, (i2, j2)]:
                todo.append((pi, i, pj, j))
                pi, pj = i + 1, j + 1
            out += anchors
        elif i2 - i1 == j2 - j1:
            out += zip(range(i1, i2), range(j1, j2), strict=True)
        else:
            out += [(i1 + i, j1 + j) for i, j in _by_similarity(a[i1:i2], b[j1:j2])]
    return sorted(out)


def _signatures(parsed: dict) -> dict[str, tuple[dict[int, Signature], dict[int, Signature]]]:
    """Per sheet: the signature of each non-empty row and of each non-empty column."""
    rows: dict[str, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    cols: dict[str, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for c in parsed.get("cells", {}).values():
        m = ADDR.match(c["addr"])
        r, col = int(m.group(2)), column_index_from_string(m.group(1))
        mark = None
        v = c.get("value")
        if "text" in c:
            mark = c["text"].strip()
        elif isinstance(v, str) and DATE.match(v) or isinstance(v, int) and 1980 <= v <= 2100:
            mark = str(v)  # dates and year headers say what a row or column is; other numbers do not
        rows[c["sheet"]][r].append((col, mark))
        cols[c["sheet"]][col].append((r, mark))

    def sig(marks: list) -> Signature:
        return tuple(m for _, m in sorted(marks, key=lambda x: x[0]) if m)

    return {s: ({r: sig(x) for r, x in rows[s].items()}, {k: sig(x) for k, x in cols[s].items()}) for s in rows}


def _relocated(a: list[Signature], b: list[Signature]) -> list[tuple[int, int]]:
    """Pairs that were moved past other rows: found once on each side, but not in the same order."""
    ca, cb = Counter(a), Counter(b)
    at = {s: j for j, s in enumerate(b) if s and cb[s] == 1}
    unique = [(i, at[s]) for i, s in enumerate(a) if ca[s] == 1 and s in at]
    in_order = set(_increasing(unique))
    return [p for p in unique if p not in in_order]


def _axis(old: dict[int, Signature], new: dict[int, Signature]) -> AxisMap:
    a, b = sorted(old), sorted(new)
    cut = {a[i]: b[j] for i, j in _relocated([old[p] for p in a], [new[p] for p in b])}
    landed = set(cut.values())
    # match the rest without the moved rows, or a swap would look like two renamed rows
    a2, b2 = [p for p in a if p not in cut], [p for p in b if p not in landed]
    pairs = {a2[i]: b2[j] for i, j in match([old[p] for p in a2], [new[p] for p in b2])} | cut
    kept = set(pairs.values())
    return AxisMap(pairs, [p for p in a if p not in pairs], [p for p in b if p not in kept], sorted(cut))


def _contents(parsed: dict) -> dict[str, tuple[Counter, Counter]]:
    """Per sheet: how often each text occurs, and each text, formula or number, wherever it is."""
    texts: dict[str, Counter] = defaultdict(Counter)
    everything: dict[str, Counter] = defaultdict(Counter)
    for c in parsed.get("cells", {}).values():
        if "text" in c:
            texts[c["sheet"]][c["text"].strip()] += 1
        everything[c["sheet"]][str(c.get("text") or c.get("formula") or c.get("value"))] += 1
    return {s: (texts[s], everything[s]) for s in everything}


def _overlap(a: Counter, b: Counter) -> float:
    total = a.total() + b.total()
    return 2 * (a & b).total() / total if total else 0.0


def renamed_sheets(old: dict, new: dict) -> dict[str, str]:
    """Old name -> new name for sheets that exist under one name only but have mostly the same content.

    Best matches first. The whole content decides between several tabs built from one template, whose
    labels are all the same.
    """
    a, b = _contents(old), _contents(new)
    scores = []
    for i, s in enumerate(a):
        for j, t in enumerate(b):
            if s in b or t in a:
                continue
            words, everything = _overlap(a[s][0], b[t][0]), _overlap(a[s][1], b[t][1])
            if max(words, everything) >= MIN_SHEET_OVERLAP and everything >= MIN_SHEET_OVERLAP / 2:
                scores.append((-everything, -words, abs(i - j), s, t))
    out: dict[str, str] = {}
    for *_, s, t in sorted(scores):
        if s not in out and t not in out.values():
            out[s] = t
    return out


def align(old: dict, new: dict) -> dict[str, SheetMap]:
    """For each sheet of `old` that is also in `new` (perhaps renamed): its new name, row map and column map."""
    a, b = _signatures(old), _signatures(new)
    names = {s: s for s in a if s in b} | renamed_sheets(old, new)
    was, now = _by_sheet(old), _by_sheet(new)
    found = {s: SheetMap(_axis(a[s][0], b[t][0]), _axis(a[s][1], b[t][1]), s, t) for s, t in names.items()}
    # Formulas read other sheets, so a sheet can only be judged together with the layout of the others.
    # Start from what the labels say and repeat, because rejecting one sheet's match can change another's.
    best = dict(found)
    for _ in range(MAX_LAYOUT_PASSES):
        before = dict(best)
        for s, t in names.items():
            best[s] = _best_layout(found[s], was[s], now[t], best)
        if best == before:
            break
    return best


def _by_sheet(parsed: dict) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    for cid, c in parsed.get("cells", {}).items():
        if "text" not in c:
            out[c["sheet"]][cid] = c
    return out


def _best_layout(found: SheetMap, old: dict[str, dict], new: dict[str, dict], others: dict[str, SheetMap]) -> SheetMap:
    """`found`, unless ignoring the row moves, the column moves or both explains the sheet better.

    Labels can mislead: in a daily report the date headers roll forward one column while every formula
    stays where it is, which looks like an inserted column. The better layout is the one that leaves
    fewer formulas different, then fewer typed numbers; on a tie the labels win.
    """
    if not (found.rows.moved or found.cols.moved):
        return found

    def unexplained(sm: SheetMap) -> tuple[int, int]:
        maps = {**others, sm.old_name: sm}
        formulas = numbers = 0
        for cid, c in old.items():
            other = new.get(move_cell(cid, maps) or "", {})
            if "formula" in c:
                formulas += not same_formula(move_formula(c["formula"], sm.old_name, maps), other.get("formula"))
            else:
                numbers += c.get("value") != other.get("value")
        return formulas, numbers

    still = AxisMap()
    options = [found]
    if found.rows.moved and found.cols.moved:
        options += [replace(found, cols=still), replace(found, rows=still)]
    options.append(replace(found, rows=still, cols=still))
    best, fewest = found, unexplained(found)
    for option in options[1:]:
        if fewest == (0, 0):
            break
        left = unexplained(option)
        if left < fewest:
            best, fewest = option, left
    return best


def move_cell(cid: str, maps: dict[str, SheetMap]) -> str | None:
    """Where an old cell is in the new version ("Sheet!A1"); None if its row or column was removed."""
    sheet, addr = cid.rsplit("!", 1)
    sm = maps.get(sheet)
    if sm is None or not sm.changed:
        return cid
    m = ADDR.match(addr)
    r, c = sm.rows.where(int(m.group(2))), sm.cols.where(column_index_from_string(m.group(1)))
    return None if r is None or c is None else f"{sm.new_name}!{get_column_letter(c)}{r}"


def _quoted(sheet: str) -> str:
    return sheet if PLAIN_NAME.fullmatch(sheet) else "'" + sheet.replace("'", "''") + "'"


def _move_operand(text: str, own_sheet: str, maps: dict[str, SheetMap]) -> str:
    prefix, bang, addr = text.rpartition("!")
    if "[" in prefix:
        return text  # another workbook
    sheet = prefix.strip("'").replace("''", "'") if bang else own_sheet
    sm = maps.get(sheet)
    if sm is None or not sm.changed:
        return text
    if bang and sm.renamed:
        prefix = _quoted(sm.new_name)
    ends = [ENDPOINT.match(e.upper()) for e in addr.split(":")]
    if len(ends) > 2 or not all(m and (m.group(2) or m.group(4)) for m in ends):
        return f"{prefix}{bang}{addr}"  # a defined name
    if len(ends) == 1 and not (ends[0].group(2) and ends[0].group(4)):
        return f"{prefix}{bang}{addr}"  # a name such as TAX, not a cell
    cols = [column_index_from_string(m.group(2)) if m.group(2) else None for m in ends]
    rows = [int(m.group(4)) if m.group(4) else None for m in ends]
    if len(ends) == 1:
        cols, rows = [sm.cols.where(cols[0])], [sm.rows.where(rows[0])]
        if cols[0] is None or rows[0] is None:
            return f"{prefix}{bang}#REF!"
    else:
        if None not in cols:
            cols = sm.cols.span(*cols)
        if None not in rows:
            rows = sm.rows.span(*rows)
        if cols is None or rows is None:
            return f"{prefix}{bang}#REF!"
    out = [
        # "$3" in a whole-row range is matched with its "$" in the first group
        f"{m.group(1)}{get_column_letter(c) if c else ''}{m.group(3)}{r or ''}"
        for m, c, r in zip(ends, cols, rows, strict=True)
    ]
    return f"{prefix}{bang}{':'.join(out)}"


def move_formula(formula: str, own_sheet: str, maps: dict[str, SheetMap]) -> str:
    """An old formula with its references rewritten to where those cells are in the new version."""
    if not any(sm.changed for sm in maps.values()):
        return formula
    try:
        tokens = Tokenizer(formula).items
    except Exception:  # noqa: BLE001 - malformed formula text: compare it as written
        return formula
    return "=" + "".join(
        _move_operand(t.value, own_sheet, maps) if t.type == Token.OPERAND and t.subtype == Token.RANGE else t.value
        for t in tokens
    )


def same_formula(a: str | None, b: str | None) -> bool:
    """Equal, also when only one of them has quotes around a sheet name ('Costs'!A1 and Costs!A1)."""
    if a == b:
        return True
    if a is None or b is None or "'" not in a + b:
        return False
    return _unquoted(a) == _unquoted(b)


def _unquoted(formula: str) -> str:
    """The formula without unneeded quotes around sheet names. Text inside the formula is left alone."""
    try:
        tokens = Tokenizer(formula).items
    except Exception:  # noqa: BLE001 - malformed formula text: compare it as written
        return formula
    return "=" + "".join(
        QUOTED.sub(r"\1!", t.value) if t.type == Token.OPERAND and t.subtype == Token.RANGE else t.value for t in tokens
    )


def layout_changes(maps: dict[str, SheetMap]) -> list[str]:
    """One line per sheet that was renamed, or had rows or columns added, removed or moved."""
    out = []
    for sm in maps.values():
        if sm.renamed:
            out.append(f"{sm.new_name}: renamed from {sm.old_name}")
        for axis, am, name in (("rows", sm.rows, str), ("columns", sm.cols, get_column_letter)):
            if not am.moved:
                continue
            parts = [
                f"{len(ps)} {what} ({', '.join(map(name, ps[:8]))}{', ...' if len(ps) > 8 else ''})"
                for what, ps in (("added", am.added), ("removed", am.removed))
                if ps
            ]
            if am.relocated:
                cut = [f"{name(p)} to {name(am.pairs[p])}" for p in am.relocated]
                parts.append(f"{len(cut)} moved ({', '.join(cut[:8])}{', ...' if len(cut) > 8 else ''})")
            out.append(f"{sm.new_name}: {axis} {', '.join(parts) or 'shifted by empty ones'}")
    return out
