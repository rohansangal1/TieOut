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

If no row or column moved, nothing changes: cells are compared by address, exactly as before.
Not handled: renamed sheets (all cells show as removed and added) and rows moved to another place.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils.cell import column_index_from_string, get_column_letter

MIN_SIMILARITY = 0.6  # how alike two labels must be to pair rows in a gap of unequal size
MAX_GAP_PRODUCT = 40_000  # largest gap (old rows x new rows) compared by similarity
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
ADDR = re.compile(r"([A-Z]+)(\d+)$")
ENDPOINT = re.compile(r"(\$?)([A-Z]{1,3})?(\$?)(\d+)?$")

Signature = tuple


@dataclass
class AxisMap:
    """Old position -> new position along one axis of one sheet."""

    pairs: dict[int, int] = field(default_factory=dict)
    removed: list[int] = field(default_factory=list)  # old positions with no partner
    added: list[int] = field(default_factory=list)  # new positions with no partner

    def __post_init__(self) -> None:
        self.moved = any(a != b for a, b in self.pairs.items())
        self._old = sorted(self.pairs)
        self._gone = set(self.removed)

    def where(self, pos: int) -> int | None:
        """The new position of `pos`; None if it was removed. An empty row moves with the row above it."""
        if not self.moved:
            return pos
        if pos in self.pairs:
            return self.pairs[pos]
        if pos in self._gone:
            return None
        k = bisect_right(self._old, pos)
        if k == 0:
            return pos
        anchor = self._old[k - 1]
        return self.pairs[anchor] + pos - anchor

    def range_end(self, pos: int, inward: int) -> int | None:
        """Like `where`, but a removed end of a range shrinks to the nearest kept position, as in Excel."""
        there = self.where(pos)
        if there is not None:
            return there
        k = bisect_left(self._old, pos) if inward > 0 else bisect_right(self._old, pos) - 1
        return self.pairs[self._old[k]] if 0 <= k < len(self._old) else None


@dataclass
class SheetMap:
    rows: AxisMap
    cols: AxisMap

    @property
    def moved(self) -> bool:
        return self.rows.moved or self.cols.moved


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


def _axis(old: dict[int, Signature], new: dict[int, Signature]) -> AxisMap:
    a, b = sorted(old), sorted(new)
    pairs = {a[i]: b[j] for i, j in match([old[p] for p in a], [new[p] for p in b])}
    kept = set(pairs.values())
    return AxisMap(pairs, [p for p in a if p not in pairs], [p for p in b if p not in kept])


def align(old: dict, new: dict) -> dict[str, SheetMap]:
    """Row and column maps for each sheet that is in both parsed workbooks."""
    a, b = _signatures(old), _signatures(new)
    return {s: SheetMap(_axis(a[s][0], b[s][0]), _axis(a[s][1], b[s][1])) for s in a if s in b}


def move_cell(cid: str, maps: dict[str, SheetMap]) -> str | None:
    """Where an old cell is in the new version ("Sheet!A1"); None if its row or column was removed."""
    sheet, addr = cid.rsplit("!", 1)
    sm = maps.get(sheet)
    if sm is None or not sm.moved:
        return cid
    m = ADDR.match(addr)
    r, c = sm.rows.where(int(m.group(2))), sm.cols.where(column_index_from_string(m.group(1)))
    return None if r is None or c is None else f"{sheet}!{get_column_letter(c)}{r}"


def _move_operand(text: str, own_sheet: str, maps: dict[str, SheetMap]) -> str:
    prefix, bang, addr = text.rpartition("!")
    if "[" in prefix:
        return text  # another workbook
    sheet = prefix.strip("'").replace("''", "'") if bang else own_sheet
    sm = maps.get(sheet)
    if sm is None or not sm.moved:
        return text
    ends = addr.split(":")
    found = [ENDPOINT.match(e.upper()) for e in ends]
    if len(ends) > 2 or not all(m and (m.group(2) or m.group(4)) for m in found):
        return text  # a defined name
    if len(ends) == 1 and not (found[0].group(2) and found[0].group(4)):
        return text  # a name such as TAX, not a cell
    out = []
    for k, m in enumerate(found):
        c, r = m.group(2), m.group(4)
        c = column_index_from_string(c) if c else None
        r = int(r) if r else None
        if len(ends) == 1:
            c2, r2 = sm.cols.where(c), sm.rows.where(r)
        else:
            inward = 1 if k == 0 else -1
            c2 = sm.cols.range_end(c, inward) if c else None
            r2 = sm.rows.range_end(r, inward) if r else None
        if (c and c2 is None) or (r and r2 is None):
            return f"{prefix}{bang}#REF!"
        # "$3" in a whole-row range is matched with its "$" in the first group
        out.append(f"{m.group(1)}{get_column_letter(c2) if c2 else ''}{m.group(3)}{r2 or ''}")
    return f"{prefix}{bang}{':'.join(out)}"


def move_formula(formula: str, own_sheet: str, maps: dict[str, SheetMap]) -> str:
    """An old formula with its references rewritten to where those cells are in the new version."""
    if not any(sm.moved for sm in maps.values()):
        return formula
    try:
        tokens = Tokenizer(formula).items
    except Exception:  # noqa: BLE001 - malformed formula text: compare it as written
        return formula
    return "=" + "".join(
        _move_operand(t.value, own_sheet, maps) if t.type == Token.OPERAND and t.subtype == Token.RANGE else t.value
        for t in tokens
    )


def layout_changes(maps: dict[str, SheetMap]) -> list[dict]:
    """Rows and columns added or removed on each sheet where something moved, for a one-line summary."""
    out = []
    for sheet, sm in maps.items():
        for axis, am in (("rows", sm.rows), ("columns", sm.cols)):
            if am.moved:
                name = str if axis == "rows" else get_column_letter
                out.append(
                    {
                        "sheet": sheet,
                        "axis": axis,
                        "added": [name(p) for p in am.added],
                        "removed": [name(p) for p in am.removed],
                    }
                )
    return out
