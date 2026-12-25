"""The local rating and labelling page: saves into the CSVs, stays blind, and lets nobody else in."""

import csv
import http.client
import json
import threading

import pytest
from openpyxl import Workbook

from tieout.cli import main
from tieout.eval.qa_rating import HEADER, USABLE
from tieout.eval.rate_app import LABEL, App, Sheet, _show, context, has_answers, make_server, score_labels
from tieout.eval.rating import CRITERIA, make_sheet

RATING_HEADER = ["item", "where", "facts", "A", "B"]
RATING_HEADER += [f"{s}_{c}" for s in "AB" for c in CRITERIA] + ["preferred (A/B/tie)", "notes"]
SECRET = "Jane Doe 555-0100"


@pytest.fixture
def served(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Calc"
    ws.append(["", "Q1", "Q2", "Q3", "Q4"])
    ws.append(["Revenue", 10, 11, 12, 13])
    ws.append(["Cost", 1, 2, 3, 4])
    ws.append(["Profit", "=B2-B3", "=C2+C3", "=D2-D3", "=E2-E3"])
    ws.append([SECRET])
    wb.save(tmp_path / "real.xlsx")
    rating, labels = tmp_path / "rating_sheet.csv", tmp_path / "labels.csv"
    with open(rating, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(RATING_HEADER)
        for i in (1, 2):
            w.writerow([i, "x.xlsx", "Target: 5\nUpside: 2%", "one,\ntwo", 'say "hi"'] + [""] * 8)
    (tmp_path / "rating_key.json").write_text('{"1": {"ai": "A"}}')
    labels.write_text(
        f"file,cell,rule,{LABEL},notes\n"
        '"real.xlsx","Calc!C4",inconsistent_row_formula,,\n"gone.xlsx","Calc!C4",external_link,,\n'
    )
    app = App(rating, labels, tmp_path)
    server = make_server(app)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None, token=app.token, host=None):
        port = server.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"X-Token": token, "Host": host or f"127.0.0.1:{port}"}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = conn.getresponse()
        return r.status, r.read().decode()

    yield call, app, tmp_path
    server.shutdown()
    server.server_close()


def test_a_click_is_saved_and_other_rows_are_untouched(served):
    call, app, _ = served
    before = app.sheets["rating"].read()[1]
    body = {"sheet": "rating", "id": "2", "values": {"A_accurate": "4", "notes": 'tricky, "quoted"\nnote'}}
    assert call("POST", "/save", body)[0] == 200
    after = app.sheets["rating"].read()[1]
    assert after[0] == before[0]
    assert after[1] == {**before[1], "A_accurate": "4", "notes": 'tricky, "quoted"\nnote'}


def test_edits_made_elsewhere_are_kept(served):
    call, app, tmp_path = served
    labels = tmp_path / "labels.csv"
    labels.write_text(labels.read_text().replace("external_link,,", "external_link,n,from Excel"))
    call(
        "POST", "/save", {"sheet": "labels", "id": "real.xlsx|Calc!C4|inconsistent_row_formula", "values": {LABEL: "y"}}
    )
    assert [(r[LABEL], r["notes"]) for r in app.sheets["labels"].read()[1]] == [("y", ""), ("n", "from Excel")]


@pytest.mark.parametrize(
    "body",
    [
        {"sheet": "rating", "id": "1", "values": {"A_accurate": "9"}},
        {"sheet": "rating", "id": "1", "values": {"where": "changed"}},
        {"sheet": "rating", "id": "77", "values": {"A_accurate": "3"}},
        {"sheet": "other", "id": "1", "values": {}},
        {"sheet": "rating", "id": "1", "values": {"notes": "x" * 3000}},
        ["not an object"],
    ],
)
def test_bad_saves_are_refused(served, body):
    call, app, _ = served
    before = app.sheets["rating"].path.read_bytes()
    assert call("POST", "/save", body)[0] == 400
    assert app.sheets["rating"].path.read_bytes() == before


def test_only_the_page_with_the_token_gets_in(served):
    call, app, _ = served
    for path in ("/", "/items", "/context?id=x"):
        assert call("GET", path, token="wrong")[0] == 403
        assert call("GET", path, host="evil.example")[0] == 403
    assert call("GET", f"/?t={app.token}", token="")[0] == 200


def test_the_page_never_gives_away_the_key(served):
    call, app, _ = served
    items = json.loads(call("GET", "/items")[1])
    assert set(items["rating"][0]) == {"id", *RATING_HEADER}
    assert call("GET", "/rating_key.json")[0] == 404


def test_context_shows_the_flagged_cell_and_its_neighbours(served, capfd):
    call, _, tmp_path = served
    before = sorted(p.name for p in tmp_path.iterdir())
    status, text = call("GET", "/context?id=real.xlsx%7CCalc!C4%7Cinconsistent_row_formula")
    c = json.loads(text)
    assert status == 200 and "different pattern" in c["message"]
    assert [f["formula"] for f in c["formulas"]] == ["=B2-B3", "=C2+C3", "=D2-D3"]
    marks = {(c["columns"][k], c["rows"][i]): g["mark"] for i, line in enumerate(c["grid"]) for k, g in enumerate(line)}
    assert {k: v for k, v in marks.items() if v} == {("B", 4): "related", ("C", 4): "target", ("D", 4): "related"}
    # cells of real files reach the page only: nothing is written or printed
    assert SECRET in text
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert SECRET not in "".join(capfd.readouterr())
    assert "not in" in json.loads(call("GET", "/context?id=gone.xlsx%7CCalc!C4%7Cexternal_link")[1])["error"]


def test_context_keeps_row_labels_and_header_in_view(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    for r in range(1, 40):
        ws.cell(r, 1, f"row {r}")
    ws["M1"] = "FY9"
    ws["M30"], ws["M30"].number_format = 18, "0%"
    wb.save(tmp_path / "w.xlsx")
    c = context(tmp_path / "w.xlsx", "S!M30", "percent_outlier")
    assert c["columns"][0] == "A" and c["rows"][0] == 1
    assert "1,800%" in c["message"]


def test_negative_zero_is_shown_as_zero():
    assert _show({"value": -0.0}) == "0"


def test_answers_are_rated_on_the_same_page(tmp_path):
    p = tmp_path / "qa_sheet.csv"
    p.write_text(",".join(HEADER) + "\n1,why?,,because [F1],,facts,,,,,\n")
    sheet = App(None, None, tmp_path, answers=p).sheets["answers"]
    sheet.save("1", {"accurate": "5", USABLE: "y", "notes": "good"})
    assert sheet.read()[1][0] | {"accurate": "5", USABLE: "y", "notes": "good"} == sheet.read()[1][0]
    assert has_answers(p)
    for bad in ({USABLE: "maybe"}, {"answer": "changed"}, {"clear": "6"}):
        with pytest.raises(ValueError, match="not allowed"):
            sheet.save("1", bad)


def test_label_score(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text(f"file,cell,rule,{LABEL},notes\na,S!A1,r1,y,\na,S!A2,r1,N,\na,S!A3,r1,unsure,\na,S!A4,r2,,\n")
    s = score_labels(p)
    assert s["per_rule"]["r1"]["precision"] == 0.5 and s["per_rule"]["r1"]["unsure"] == 1
    assert s["per_rule"]["r2"]["precision"] is None and s["all"]["not_labelled"] == 1


def test_a_filled_in_sheet_is_never_overwritten(tmp_path):
    p = tmp_path / "rating_sheet.csv"
    report = tmp_path / "report.json"
    report.write_text("[]")
    make_sheet(report, tmp_path)
    assert not has_answers(p)
    p.write_text("item,A_accurate\n1,4\n")
    with pytest.raises(SystemExit, match="already has ratings"):
        make_sheet(report, tmp_path)
    assert Sheet(p, "rating").read()[1] == [{"item": "1", "A_accurate": "4"}]


def test_rate_needs_a_sheet(tmp_path):
    with pytest.raises(SystemExit, match="nothing to rate"):
        none = [x for name in ("rating", "labels", "answers") for x in (f"--{name}", str(tmp_path / f"{name}.csv"))]
        main(["rate", *none])
