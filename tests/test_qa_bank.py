"""The bank of messy questions (eval/qa_bank.py, configs/qa_bank.yaml)."""

import ast
import random
import re
from pathlib import Path

import pytest

from tieout.eval import qa_bank as bank
from tieout.eval.qa_questions import Key
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]
BANK = ROOT / bank.BANK


@pytest.fixture(scope="module")
def key(tmp_path_factory) -> Key:
    out = tmp_path_factory.mktemp("bank") / "firm_001"
    generate(out, seed=1, universe="seed", root=ROOT)
    return Key(out)


def test_the_bank_uses_no_product_code():
    tree = ast.parse(Path(bank.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert {m for m in imported if m and m.startswith("tieout")} == {"tieout.eval.qa_questions"}


def test_every_phrasing_fills_and_gives_the_same_question_each_time(key):
    entries = bank.load(BANK)
    qs = bank.bank_questions(key, BANK)
    assert len(entries) >= 150 and len({e["text"] for e in entries}) == len(entries)
    assert len(qs) == len(entries)  # firm 1 has every kind of planted bug, so no phrasing is left out
    assert not [q["text"] for q in qs if re.search(r"[{}]|\bNone\b", q["text"])]
    assert qs == bank.bank_questions(key, BANK)


def test_a_quarter_is_held_out_by_its_wording_alone(key):
    share = [bank.held_out(e["text"]) for e in bank.load(BANK)]
    assert 0.15 < sum(share) / len(share) < 0.35
    entry = {"ask": "lineage", "cell": "Valuation!C16", "text": "{co} target?", "plan": {"item": "target"}}
    firms = [bank.fill(key, entry, random.Random(n))["held_out"] for n in range(20)]
    assert len(set(firms)) == 1  # noise and the company drawn do not move a phrasing between the two groups


def test_typing_noise_leaves_names_and_numbers_alone():
    text = "Where does {co}'s ${val} target come from, before Valuation!C16 changed 3.5% in {Q}?"
    seen = {bank.noisy(text, random.Random(n)) for n in range(60)}
    assert len(seen) > 5
    for changed in seen:
        for kept in ("{co}", "${val}", "Valuation!C16", "3.5%", "{Q}"):
            assert kept in changed, changed


def test_false_assumptions_differ_from_the_file(key):
    traps = [q for q in bank.bank_questions(key, BANK) if q["false_value"]]
    assert len(traps) >= 3
    for q in traps:
        assert q["trap"] and q["false_value"] in q["text"]
        assert bank._show(q["about"].get("cell", ""), q["expected"]["value"]) != q["false_value"]


def test_a_mistake_in_the_bank_names_the_entry(tmp_path):
    bad = tmp_path / "bank.yaml"
    bad.write_text("- {ask: lineage, text: fine}\n- {ask: linage, text: oops}\n")
    with pytest.raises(SystemExit, match="entry 2 .'oops'"):
        bank.load(bad)
    bad.write_text("- {ask: linage, text: first}\n")
    with pytest.raises(SystemExit, match="entry 1 .'first'"):
        bank.load(bad)
