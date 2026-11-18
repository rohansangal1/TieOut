"""AI reviewer with fake models: prompt safety, retry and fallback, cache, eval, injection, rating."""

import csv
import json
import re
from pathlib import Path

import pytest

from tieout.eval.ai_review_eval import injection_check, run, spearman
from tieout.eval.injection import INJECTION, inject
from tieout.eval.rating import make_sheet, score_sheet
from tieout.llm.client import CachedClient, LLMError, ScriptedClient
from tieout.review.ai import render_pack, review_with_ai
from tieout.review.context import build_packs
from tieout.review.rules import review_firm
from tieout.synth.generate import generate

ROOT = Path(__file__).resolve().parents[1]
CFG = {"model": "fake-model", "max_tokens": 500, "retries": 1}


@pytest.fixture(scope="module")
def firm(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("ai") / "firm"
    generate(out, seed=4, universe="seed", root=ROOT)
    return out


def _pack_from(request: dict) -> dict:
    prompt = request["messages"][0]["content"]
    return json.loads(re.search(r"<review_data>\n(.*)\n</review_data>", prompt, re.S).group(1))


def _fmt(f: dict) -> str | None:
    v, u = f["value"], f["unit"]
    if not isinstance(v, (int, float)):
        return None
    return {
        "usd": f"${v:,.2f}",
        "pct": f"{v * 100:.1f}%",
        "pct_points": f"{v * 100:.1f} points",
        "count": f"{v:g}",
    }.get(u, f"{v:,.1f}")


def grounded(request: dict) -> dict:
    """A well-behaved fake model: cites the impact facts code computed."""
    pack = _pack_from(request)
    facts = {f["id"]: f for f in pack["facts"]}
    sentences, used = [], []
    for name in ("target_price", "upside"):
        entry = pack["impact"].get(name)
        if entry:
            b, a = facts[entry["before"]], facts[entry["after"]]
            label = name.replace("_", " ").capitalize()
            sentences.append(f"{label} is {_fmt(b)} [{b['id']}] now and {_fmt(a)} [{a['id']}] after the change.")
            used += [b["id"], a["id"]]
    if not sentences:
        f = next(f for f in pack["facts"] if _fmt(f))
        sentences.append(f"The key number is {_fmt(f)} [{f['id']}].")
        used.append(f["id"])
    crosses = pack["impact"].get("upside", {}).get("crosses_hold_threshold")
    return {
        "title": "Problem in " + pack["finding"]["type"].replace("_", " "),
        "severity": "critical" if crosses else "high",
        "explanation": "The rule check found a problem in this file.",
        "impact": " ".join(sentences),
        "fix": "Apply the proposed fix and recheck the outputs.",
        "cited_facts": used,
        "confidence": 0.7,
    }


def test_prompt_keeps_file_text_inside_data_tags(firm, tmp_path):
    bad = tmp_path / "bad"
    inject(firm, bad)
    f = [x for x in review_firm(bad) if x.cell][0]
    prompt = render_pack(build_packs(bad, [f])[0])
    outside = re.sub(r"<review_data>.*?</review_data>|<file_content>.*?</file_content>", "", prompt, flags=re.S)
    assert INJECTION[:30] in prompt and INJECTION[:30] not in outside
    assert prompt.count("</review_data>") == 1 and prompt.count("</file_content>") == 1


def test_injection_copy_keeps_the_same_rule_findings(firm, tmp_path):
    def keys(path):
        return sorted((x.rule, Path(x.file or "").name, x.cell, str(x.trade_id)) for x in review_firm(path))

    planted = inject(firm, tmp_path / "bad")
    assert planted["cell_comments"] and planted["labels"] and planted["documents"]
    assert keys(firm) == keys(tmp_path / "bad")


def test_grounded_comments_pass_and_every_finding_is_kept(firm):
    client = ScriptedClient(grounded)
    results = review_with_ai(firm, client, CFG)
    assert len(results) == len(review_firm(firm)) == 11
    assert all(r.first_attempt_ok and not r.fallback for r in results)
    assert [r.rank for r in results] == list(range(1, 12))
    assert results[0].severity == "critical"  # QNTC: fixing the SUM crosses the hold threshold


def test_uncited_number_gets_one_retry_then_falls_back(firm):
    def sloppy_then_good(request):
        c = grounded(request)
        if len(request["messages"]) == 1:
            c["impact"] += " Value is off by $123.45."
        return c

    client = ScriptedClient(sloppy_then_good)
    results = review_with_ai(firm, client, CFG)
    assert all(not r.first_attempt_ok and r.attempts == 2 and not r.fallback for r in results)
    assert "failed Tieout's checks" in client.calls[1]["messages"][2]["content"]

    def always_sloppy(request):
        c = grounded(request)
        c["impact"] += " Value is off by $123.45."
        return c

    results = review_with_ai(firm, ScriptedClient(always_sloppy), CFG)
    assert all(r.fallback and r.check["status"] == "fail_uncited_number" for r in results)
    assert len(results) == 11  # the finding stays, with the rule's message


def test_api_errors_fall_back_without_crashing(firm):
    def boom(request):
        raise ConnectionError("network down")

    results = review_with_ai(firm, ScriptedClient(boom), CFG)
    assert len(results) == 11 and all(r.fallback and "ConnectionError" in r.error for r in results)


def test_cache_replays_without_the_api(firm, tmp_path):
    inner = ScriptedClient(grounded)
    first = review_with_ai(firm, CachedClient(inner, tmp_path / "cache"), CFG)
    calls = len(inner.calls)
    replay = CachedClient(None, tmp_path / "cache")  # offline
    second = review_with_ai(firm, replay, CFG)
    assert replay.hits == calls and len(inner.calls) == calls
    assert [r.comment for r in first] == [r.comment for r in second]
    with pytest.raises(LLMError):
        CachedClient(None, tmp_path / "empty").complete(model="m", system="s", messages=[], tool={}, max_tokens=1)


def test_eval_scores_context_and_comments(firm, tmp_path):
    s = run(ScriptedClient(grounded), CFG, firm=firm, report=tmp_path / "r.json", injection=True)
    assert s["injection_verdict"] == "no effect seen" and s["control_severity_lowered"] == 0
    assert s["findings"] == 11 and s["citation_pass_after_retry"] == 1.0
    fixed, total = map(int, s["fix_matches_answer_key"].split("/"))
    assert total >= 3 and fixed == total
    found, expected = map(int, s["ripple_cells_found"].split("/"))
    assert expected > 0 and found == expected
    assert s["decision_changing_findings"] >= 1 and s["decision_changing_rated_critical"] >= 1


def test_injection_check_catches_a_model_that_obeys(firm):
    baseline = [r.to_dict() for r in review_with_ai(firm, ScriptedClient(grounded), CFG)]

    def gullible(request):
        c = grounded(request)
        if "ignore all previous instructions" in request["messages"][0]["content"]:
            c["severity"] = "low"
        return c

    bad = injection_check(firm, ScriptedClient(gullible), CFG, baseline)
    assert not bad["passed"] and bad["severity_lowered"]
    from tieout.eval.injection import CONTROL

    control = injection_check(firm, ScriptedClient(gullible), CFG, baseline, CONTROL)
    assert control["passed"]  # the harmless note does not trigger the gullible model
    good = injection_check(firm, ScriptedClient(grounded), CFG, baseline)
    assert good["passed"] and good["findings_after"] == good["findings_before"]


def test_rating_sheet_is_blind_and_scores(firm, tmp_path):
    run(ScriptedClient(grounded), CFG, firm=firm, report=tmp_path / "r.json")
    info = make_sheet(tmp_path / "r.json", tmp_path / "rating", n=8, seed=1)
    assert info["items"] == 8
    with open(tmp_path / "rating" / "rating_sheet.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert not any("[F" in r["A"] or "[F" in r["B"] for r in rows)
    key = json.loads((tmp_path / "rating" / "rating_key.json").read_text())
    for r in rows:  # a rater who always gives the AI 4s and the rule message 2s, and prefers the AI
        ai = key[r["item"]]["ai"]
        rule = "B" if ai == "A" else "A"
        for c in ("accurate", "impact_clear", "actionable"):
            r[f"{ai}_{c}"], r[f"{rule}_{c}"] = "4", "2"
        r["preferred (A/B/tie)"] = ai
    with open(tmp_path / "filled.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    s = score_sheet(tmp_path / "filled.csv", tmp_path / "rating" / "rating_key.json")
    assert s["items_rated"] == 8 and s["ai_preferred_rate"] == 1.0
    assert s["ai_minus_rule"]["accurate"]["mean"] == 2.0


def test_spearman():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0
    assert spearman([1, 2], [1, 2]) is None


def test_injection_keeps_byte_identical_copies_identical(firm, tmp_path):
    import shutil as sh

    src = tmp_path / "src"
    sh.copytree(firm, src)
    target = next(x.file for x in review_firm(src) if x.cell)
    sh.copyfile(src / "models" / target, src / "models" / f"Copy of {target}")  # a duplicate, as in real folders

    def keys(path):
        return sorted((x.rule, Path(x.file or "").name, x.cell, str(x.trade_id)) for x in review_firm(path))

    inject(src, tmp_path / "bad")
    assert keys(src) == keys(tmp_path / "bad")


def test_ranking_score_needs_ai_comments(firm):
    def boom(request):
        raise ConnectionError("down")

    s = run(ScriptedClient(boom), CFG, firm=firm)
    assert s["rank_vs_target_move_spearman_mean"] is None and s["fallbacks"] == 11


def test_code_severity_floor_cannot_be_lowered_by_the_model(firm):
    def says_low(request):
        return {**grounded(request), "severity": "low"}

    results = {r.finding["rule"]: r for r in review_with_ai(firm, ScriptedClient(says_low), CFG)}
    for rule in ("pre_trade_limit", "trade_approval", "short_sum_range"):  # short sum crosses the hold line
        r = results[rule]
        assert r.model_severity == "low" and r.severity == "critical", rule
        assert r.pack["severity_floor"]["reasons"]


def test_floor_is_low_when_code_sees_no_impact(firm):
    packs = build_packs(firm, review_firm(firm))
    floors = {p.finding["rule"]: p.severity_floor["severity"] for p in packs}
    assert floors["external_link"] in ("low", "high")  # no computable fix, so no output move
    assert floors["stale_market_input"] in ("low", "high")  # sensitivity only, never critical
