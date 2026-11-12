"""Large multi-tab models for parser and graph stress tests.

A large model is the normal DCF plus many segment tabs. Each segment tab builds
revenue from products (volume x price) and lists cost lines. Segment revenue
feeds Forecast revenue, so every segment cell sits on a real dependency path to
the target price, as in a real bottom-up model.

Default size: 36 segment tabs, 40 products and 60 cost lines each, about 45,000
cells per workbook.
"""

from __future__ import annotations

import gzip
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tieout.synth.answer_key import Graph
from tieout.synth.modelspec import YEARS, ModelInputs, ModelSpec, Ref, Rng, build_model
from tieout.synth.universe import seed_universe
from tieout.synth.workbook import write_workbook

ALL_COLS = ["C", *YEARS]  # C = last actual year, D..H = forecast years


@dataclass
class LargeSize:
    segments: int = 36
    products: int = 40
    cost_lines: int = 60


def _weights(rng: random.Random, n: int) -> list[float]:
    raw = [rng.uniform(0.5, 1.5) for _ in range(n)]
    total = sum(raw)
    return [x / total for x in raw]


def build_large_model(p: ModelInputs, rng: random.Random, size: LargeSize | None = None) -> ModelSpec:
    size = size or LargeSize()
    s = build_model(p)
    first_seg = len(s.sheet_order)
    seg_totals: list[tuple[str, int, int]] = []  # (sheet, revenue total row, contribution row)

    p_units, p_price = 6, 6 + size.products + 2
    p_rev = p_price + size.products + 2
    rev_total = p_rev + size.products + 1
    c_first = rev_total + 3
    c_total = c_first + size.cost_lines + 1
    contrib, margin_row = c_total + 1, c_total + 2
    target_contrib = min(0.6, max(0.05, p.margin[0] + 0.05))

    for k, seg_share in enumerate(_weights(rng, size.segments), start=1):
        sh = f"Seg{k:02d}"
        tag = f"seg{k:02d}"
        s.sheet_order.append(sh)
        s.concepts.update(
            {
                f"{tag}_volume": (f"Segment {k:02d} volume", sh),
                f"{tag}_pricing": (f"Segment {k:02d} pricing", sh),
                f"{tag}_revenue": (f"Segment {k:02d} revenue", sh),
                f"{tag}_costs": (f"Segment {k:02d} costs", sh),
                f"{tag}_totals": (f"Segment {k:02d} totals", sh),
            }
        )
        s.headers[sh] = {
            "A1": f"{p.ticker} segment {k:02d} (USD millions)",
            "C4": f"{p.fy0}A",
            "J4": "Volume drift",
            "K4": "Price growth",
            "B5": "Volume (millions of units)",
        }
        for i, col in enumerate(YEARS):
            s.headers[sh][f"{col}4"] = f"Y{i + 1}E"
        s.headers[sh][f"B{p_price - 1}"] = "Price per unit (USD)"
        s.headers[sh][f"B{p_rev - 1}"] = "Revenue by product"
        s.headers[sh][f"B{c_first - 1}"] = "Cost lines (share of segment revenue)"

        seg_rev = p.revenue * seg_share
        for j, prod_share in enumerate(_weights(rng, size.products)):
            name = f"Product {k:02d}-{j + 1:02d}"
            ru, rp, rr = p_units + j, p_price + j, p_rev + j
            price0 = round(rng.uniform(5, 500), 2)
            units0 = seg_rev * prod_share / price0
            for row, suffix in ((ru, "volume"), (rp, "price"), (rr, "revenue")):
                s.label_row(sh, row, f"{name} {suffix}")
            s.add_input(sh, f"C{ru}", f"{name} volume FY0", f"{tag}_volume", units0, "num")
            s.add_input(sh, f"J{ru}", f"{name} volume drift", f"{tag}_volume", round(rng.gauss(0, 0.01), 4), "pct")
            s.add_input(sh, f"C{rp}", f"{name} price FY0", f"{tag}_pricing", price0, "usd")
            s.add_input(sh, f"K{rp}", f"{name} price growth", f"{tag}_pricing", round(rng.uniform(0, 0.03), 4), "pct")
            prev = "C"
            for i, col in enumerate(YEARS):
                y = f"Y{i + 1}"
                s.add_formula(
                    sh,
                    f"{col}{ru}",
                    f"{name} volume {y}",
                    f"{tag}_volume",
                    "{prev}*(1+{g}+{d})",
                    "num",
                    prev=Ref(sh, f"{prev}{ru}"),
                    g=Ref("Inputs", f"{col}14"),
                    d=Ref(sh, f"J{ru}", True),
                )
                s.add_formula(
                    sh,
                    f"{col}{rp}",
                    f"{name} price {y}",
                    f"{tag}_pricing",
                    "{prev}*(1+{g})",
                    "usd",
                    prev=Ref(sh, f"{prev}{rp}"),
                    g=Ref(sh, f"K{rp}", True),
                )
                prev = col
            for col in ALL_COLS:
                s.add_formula(
                    sh,
                    f"{col}{rr}",
                    f"{name} revenue {col}",
                    f"{tag}_revenue",
                    "{u}*{pr}",
                    "usd_m",
                    u=Ref(sh, f"{col}{ru}"),
                    pr=Ref(sh, f"{col}{rp}"),
                )

        s.label_row(sh, rev_total, "Segment revenue")
        for col in ALL_COLS:
            s.add_formula(
                sh,
                f"{col}{rev_total}",
                f"Segment revenue {col}",
                f"{tag}_totals",
                "SUM({r})",
                "usd_m",
                r=Rng(sh, f"{col}{p_rev}", f"{col}{p_rev + size.products - 1}"),
            )

        for j, w in enumerate(_weights(rng, size.cost_lines)):
            row = c_first + j
            s.label_row(sh, row, f"Cost line {j + 1:02d}")
            s.add_input(
                sh, f"J{row}", f"Cost line {j + 1:02d} share", f"{tag}_costs", round(w * (1 - target_contrib), 6), "pct"
            )
            for col in ALL_COLS:
                s.add_formula(
                    sh,
                    f"{col}{row}",
                    f"Cost line {j + 1:02d} {col}",
                    f"{tag}_costs",
                    "{rev}*{pct}",
                    "usd_m",
                    rev=Ref(sh, f"{col}{rev_total}"),
                    pct=Ref(sh, f"J{row}", True),
                )

        s.label_row(sh, c_total, "Total segment costs")
        s.label_row(sh, contrib, "Segment contribution")
        s.label_row(sh, margin_row, "Contribution margin")
        for col in ALL_COLS:
            s.add_formula(
                sh,
                f"{col}{c_total}",
                f"Total segment costs {col}",
                f"{tag}_totals",
                "SUM({r})",
                "usd_m",
                r=Rng(sh, f"{col}{c_first}", f"{col}{c_first + size.cost_lines - 1}"),
            )
            s.add_formula(
                sh,
                f"{col}{contrib}",
                f"Segment contribution {col}",
                f"{tag}_totals",
                "{rev}-{cost}",
                "usd_m",
                rev=Ref(sh, f"{col}{rev_total}"),
                cost=Ref(sh, f"{col}{c_total}"),
            )
            s.add_formula(
                sh,
                f"{col}{margin_row}",
                f"Contribution margin {col}",
                f"{tag}_totals",
                "{c}/{rev}",
                "pct",
                c=Ref(sh, f"{col}{contrib}"),
                rev=Ref(sh, f"{col}{rev_total}"),
            )
        seg_totals.append((sh, rev_total, contrib))

    # Rewire Forecast revenue to the bottom-up segment build
    segs = s.sheet_order[first_seg:]
    for col in YEARS:
        refs = {f"s{i}": Ref(sh, f"{col}{rev_total}") for i, sh in enumerate(segs)}
        template = "+".join("{" + key + "}" for key in refs)
        del s.cells[f"Forecast!{col}6"]
        s.add_formula(
            "Forecast",
            f"{col}6",
            f"Revenue, constant currency Y{YEARS.index(col) + 1} (segment build)",
            "revenue_build",
            template,
            "usd_m",
            **refs,
        )
    s.label_row("Forecast", 6, "Revenue, constant currency (sum of segments)")

    # Checks: segments tie out to reported history, and total contribution
    s.label_row("Forecast", 18, "Segment revenue less reported revenue, FY0 (should be 0)")
    refs = {f"s{i}": Ref(sh, f"C{rev_total}") for i, sh in enumerate(segs)}
    s.add_formula(
        "Forecast",
        "C18",
        "Segment tie-out FY0",
        "segment_rollup",
        "(" + "+".join("{" + k + "}" for k in refs) + ")-{rep}",
        "usd_m",
        rep=Ref("Inputs", "C5"),
        **refs,
    )
    s.label_row("Forecast", 19, "Total segment contribution")
    for col in YEARS:
        refs = {f"s{i}": Ref(sh, f"{col}{contrib}") for i, sh in enumerate(segs)}
        s.add_formula(
            "Forecast",
            f"{col}19",
            f"Total segment contribution Y{YEARS.index(col) + 1}",
            "segment_rollup",
            "+".join("{" + k + "}" for k in refs),
            "usd_m",
            **refs,
        )
    s.concepts["segment_rollup"] = ("Segment rollup", "Forecast")
    return s


def generate_stress(out: Path, models: int = 3, seed: int = 7, size: LargeSize | None = None) -> dict[str, Any]:
    """Write `models` large workbooks plus a compressed answer-key graph for each."""
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; choose a new --out folder")
    (out / "models").mkdir(parents=True, exist_ok=True)
    (out / "answer_key").mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    companies = seed_universe()
    summary: dict[str, Any] = {"seed": seed, "models": []}
    for i in range(models):
        c = companies[i % len(companies)]
        g0 = c.base_growth
        p = ModelInputs(
            ticker=c.ticker,
            name=c.name,
            sector=c.sector,
            fy0=c.fy0,
            revenue=c.revenue,
            operating_income=c.operating_income,
            dna=c.dna,
            capex=c.capex,
            shares=c.shares,
            net_debt=c.net_debt,
            tax_rate=c.tax_rate,
            growth=[round(g0 + (0.03 - g0) * k / 5, 4) for k in range(5)],
            margin=[round(c.margin + 0.004 * (k + 1), 4) for k in range(5)],
            dna_pct=round(c.dna / c.revenue, 4),
            capex_pct=round(c.capex / c.revenue, 4),
            nwc_pct=0.1,
            intl_share=c.intl_share,
            fx_rate=1.08,
            budget_fx=1.08,
            wacc=c.wacc,
            terminal_growth=0.025,
            price=50.0,
            sources={},
            version=1,
            quarter="2025Q4",
            as_of="2025-12-31",
            author="Stress test",
        )
        spec = build_large_model(p, rng, size)
        spec.compute()
        file_name = f"{c.ticker}_bottom_up_model_LARGE.xlsx"
        write_workbook(spec, out / "models" / file_name)
        g = Graph()
        from tieout.synth.generate import add_model_nodes  # local import avoids a cycle

        g.node(f"company:{c.ticker}", "Company", name=c.name, sector=c.sector, fictional=True)
        g.node("person:stress", "Person", name="Stress test", role="Generator")
        add_model_nodes(g, spec, file_name, "stress")
        key = out / "answer_key" / f"{c.ticker}_graph.json.gz"
        with gzip.open(key, "wt", encoding="utf-8") as f:
            json.dump({"nodes": list(g.nodes.values()), "edges": g.edges}, f)
        summary["models"].append(
            {
                "file": f"models/{file_name}",
                "answer_key": f"answer_key/{key.name}",
                "sheets": len(spec.sheet_order),
                "cells": len(spec.cells),
                "edges": len(g.edges),
                "target_price": round(spec.value("Valuation!C16"), 4),
                "tie_out_fy0": round(spec.value("Forecast!C18"), 6),
            }
        )
        print(f"stress: {file_name}: {len(spec.sheet_order)} sheets, {len(spec.cells):,} cells")
    (out / "answer_key" / "manifest.json").write_text(json.dumps(summary, indent=2))
    return summary
