"""Generate Fake Capital: models, portfolio, documents, emails and the answer key."""

from __future__ import annotations

import csv
import json
import random
import shutil
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from tieout.config import load_fund, repo_root
from tieout.synth import documents as docs
from tieout.synth.answer_key import Graph
from tieout.synth.bugs import Bug, apply_model_bug, plan_mess, plan_model_bugs
from tieout.synth.modelspec import (
    TARGET_PRICE,
    UPSIDE,
    ModelInputs,
    ModelSpec,
    build_model,
)
from tieout.synth.universe import Company, fx_path, quarter_end, real_universe, seed_universe
from tieout.synth.workbook import write_workbook

TARGET_WEIGHT = 0.105
ADD_WEIGHT = 0.105
BREACH_WEIGHT = 0.135
INVESTED_TARGET = 0.88  # aim to keep about 12% cash
TRIM_ABOVE = 0.115
BUDGET_FX = 1.08


def _r(x: float, n: int = 6) -> float:
    return round(float(x), n)


def _shift(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def add_model_nodes(
    g: Graph, spec: ModelSpec, file_name: str, author: str, extra_sheets: list[tuple[str, bool]] = ()
) -> None:
    """Add one workbook version (sheets, concepts, cells, dependencies) to the graph."""
    p = spec.inputs
    t, v = p.ticker, p.version
    wb = g.node(f"wb:{t}", "Workbook", ticker=t)
    if not g.sources_of(f"company:{t}", "MODELS"):
        g.edge(wb, "MODELS", f"company:{t}")
    wbv = g.node(f"wbv:{t}:v{v}", "WorkbookVersion", version=v, quarter=p.quarter, file_name=file_name, as_of=p.as_of)
    g.edge(wbv, "VERSION_OF", wb)
    g.edge(wbv, "AUTHORED_BY", f"person:{author}")
    if v > 1:
        g.edge(wbv, "PREVIOUS_VERSION", f"wbv:{t}:v{v - 1}")
    for sheet in spec.sheet_order:
        g.edge(g.node(f"sheet:{t}:v{v}:{sheet}", "Sheet", name=sheet, hidden=False), "IN_VERSION", wbv)
    for sheet, hidden in extra_sheets:
        g.edge(g.node(f"sheet:{t}:v{v}:{sheet}", "Sheet", name=sheet, hidden=hidden), "IN_VERSION", wbv)
    for slug, cell_ids in spec.concept_ranges().items():
        name, sheet = spec.concepts[slug]
        cid = g.node(f"concept:{t}:v{v}:{slug}", "Concept", name=name, sheet=sheet, cells=cell_ids)
        g.edge(cid, "IN_SHEET", f"sheet:{t}:v{v}:{sheet}")
    for cell in spec.cells.values():
        nid = g.node(
            f"cell:{t}:v{v}:{cell.id}",
            "Cell",
            sheet=cell.sheet,
            addr=cell.addr,
            name=cell.label,
            kind=cell.kind,
            formula=cell.formula,
            value=_r(cell.value),
        )
        g.edge(nid, "PART_OF", f"concept:{t}:v{v}:{cell.concept}")
        for dep in cell.deps:
            if dep.startswith("external:"):
                g.edge(nid, "DEPENDS_ON", g.node(dep, "ExternalRef", target=dep[len("external:") :], exists=False))
            else:
                g.edge(nid, "DEPENDS_ON", f"cell:{t}:v{v}:{dep}")
        if cell.source:
            provider = cell.source.split(":")[1]
            g.edge(nid, "SOURCED_FROM", g.node(cell.source, "DataSource", provider=provider))


STALE_MIN_MOVE = 0.01  # a planted stale number must differ from the current target by at least 1%


class Generator:
    def __init__(self, out: Path, seed: int, universe: str, root: Path | None, plant_bugs: bool = True) -> None:
        self.plant_bugs = plant_bugs
        self.root = repo_root(root)
        self.out = out
        self.seed = seed
        self.universe = universe
        self.rng = random.Random(seed)
        # Where the document and trade bugs land is drawn from a separate stream, so that placing
        # them never shifts the main stream's draws (models, prices, decisions).
        self.bug_rng = random.Random(f"{seed}:document-and-trade-bug-quarters")
        cfg = load_fund(self.root)
        self.fund = cfg["fund"]
        self.limits = cfg["risk_limits"]
        self.people = {p["id"]: p for p in cfg["people"]}
        self.quarters: list[str] = self.fund["quarters"]
        raw = self.root / "data" / "raw"
        self.companies: list[Company] = (
            seed_universe() if universe == "seed" else real_universe(raw, self.quarters, self.rng)
        )
        self.fx, self.fx_provider = fx_path(raw if universe == "real" else None, self.quarters)
        self.g = Graph()
        self.specs: dict[tuple[str, int], ModelSpec] = {}
        self.file_of: dict[tuple[str, int], str] = {}
        self.bugs: list[Bug] = []
        self.mess: list[dict] = []
        self.emails: list[dict] = []
        self.market: dict[str, dict[str, float]] = {}

    # ---------------- people ----------------

    def by_role(self, role: str) -> str:
        return next(pid for pid, p in self.people.items() if p["role"] == role)

    def analyst_for(self, sector: str) -> str:
        analysts = [pid for pid, p in self.people.items() if p["role"] == "Analyst"]
        for pid in analysts:
            if sector in self.people[pid].get("coverage", []):
                return pid
        return analysts[0]

    def email_addr(self, pid: str) -> str:
        return f"{pid}@{self.fund['email_domain']}"

    # ---------------- setup ----------------

    def setup_graph(self) -> None:
        g = self.g
        g.node("firm:fake_capital", "Firm", name=self.fund["name"], fictional=True)
        for pid, p in self.people.items():
            g.node(f"person:{pid}", "Person", name=p["name"], role=p["role"])
        g.node(
            "limit:max_single_name",
            "RiskLimit",
            kind="max_single_name_pct",
            threshold=self.limits["max_single_name_pct"],
        )
        g.node("limit:max_sector", "RiskLimit", kind="max_sector_pct", threshold=self.limits["max_sector_pct"])
        for c in self.companies:
            g.node(f"company:{c.ticker}", "Company", name=c.name, sector=c.sector, fictional=c.fictional)

    def init_assumptions(self, c: Company) -> dict[str, Any]:
        rng = self.rng
        g0 = c.base_growth
        tg = 0.02 if c.sector == "Energy" else 0.025
        return {
            "growth": [_r(g0 + (0.03 - g0) * i / 5, 4) for i in range(5)],
            "margin": [_r(c.margin + 0.004 * (i + 1), 4) for i in range(5)],
            "dna_pct": _r(c.dna / c.revenue, 4),
            "capex_pct": _r(c.capex / c.revenue, 4),
            "nwc_pct": _r(rng.uniform(0.08, 0.15), 4),
            "wacc": max(c.wacc, tg + 0.045),
            "tg": tg,
        }

    def drift(self, a: dict[str, Any]) -> None:
        rng = self.rng
        a["growth"] = [_r(x + rng.gauss(0, 0.008), 4) for x in a["growth"]]
        a["margin"] = [_r(max(0.01, x + rng.gauss(0, 0.004)), 4) for x in a["margin"]]
        a["wacc"] = _r(max(a["tg"] + 0.04, a["wacc"] + rng.gauss(0, 0.0015)), 4)

    def model_inputs(self, c: Company, a: dict[str, Any], v: int, q: str, price: float) -> ModelInputs:
        prov = c.provider
        sources = {
            k: f"source:{prov}:{c.ticker}:{k}:{c.fy0}"
            for k in ("revenue", "operating_income", "dna", "capex", "diluted_shares", "net_debt", "tax_rate")
        }
        sources["price"] = f"source:price:{c.ticker}:{quarter_end(q)}"
        sources["fx_rate"] = f"source:{self.fx_provider}:{quarter_end(q)}"
        return ModelInputs(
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
            growth=list(a["growth"]),
            margin=list(a["margin"]),
            dna_pct=a["dna_pct"],
            capex_pct=a["capex_pct"],
            nwc_pct=a["nwc_pct"],
            intl_share=c.intl_share,
            fx_rate=self.fx[q],
            budget_fx=BUDGET_FX,
            wacc=a["wacc"],
            terminal_growth=a["tg"],
            price=_r(price, 2),
            sources=sources,
            version=v,
            quarter=q,
            as_of=quarter_end(q),
            author=self.people[self.analyst_for(c.sector)]["name"],
        )

    def market_prices(self, c: Company, a: dict[str, Any]) -> dict[str, float]:
        if c.prices:
            return {q: _r(c.prices[q], 2) for q in self.quarters}
        probe = build_model(self.model_inputs(c, a, 1, self.quarters[0], 1.0))
        probe.compute()
        intrinsic = probe.value(TARGET_PRICE)
        price = intrinsic / (1 + self.rng.uniform(-0.10, 0.50))
        path = {}
        for q in self.quarters:
            path[q] = _r(max(1.0, price), 2)
            move = max(-0.3, min(0.3, self.rng.gauss(0.02, 0.1)))
            if abs(move) < 0.005:  # a quarter-end price that rounds to unchanged would be an unlabelled anomaly
                move = 0.005 if move >= 0 else -0.005
            price *= 1 + move
        return path

    # ---------------- models ----------------

    def add_model_to_graph(self, spec: ModelSpec, file_name: str, extra_sheets: list[tuple[str, bool]]) -> None:
        add_model_nodes(self.g, spec, file_name, self.analyst_for(spec.inputs.sector), extra_sheets)

    def build_models(self) -> None:
        planned = (
            plan_model_bugs(self.rng, [c.ticker for c in self.companies], list(range(2, len(self.quarters) + 1)))
            if len(self.quarters) > 1
            else {}
        )
        assumptions = {c.ticker: self.init_assumptions(c) for c in self.companies}
        for c in self.companies:
            self.market[c.ticker] = self.market_prices(c, assumptions[c.ticker])
        models_dir = self.out / "models"
        for qi, q in enumerate(self.quarters):
            v = qi + 1
            for c in self.companies:
                a = assumptions[c.ticker]
                if v > 1:
                    self.drift(a)
                spec = build_model(self.model_inputs(c, a, v, q, self.market[c.ticker][q]))
                prev = self.specs.get((c.ticker, v - 1))
                bug_type = planned.get((c.ticker, v)) if self.plant_bugs else None
                bug_fields = apply_model_bug(spec, bug_type, prev, self.quarters[qi - 1]) if bug_type else None
                spec.compute()
                analyst = self.people[self.analyst_for(c.sector)]["name"]
                initials = "".join(w[0] for w in analyst.split()).lower()
                mess = plan_mess(self.rng, spec, prev, initials)
                write_workbook(spec, models_dir / mess.file_name, mess.options)
                self.specs[(c.ticker, v)] = spec
                self.file_of[(c.ticker, v)] = mess.file_name
                extra = []
                if mess.options.scratch_sheet:
                    extra.append(("Sheet1 (2)", False))
                if mess.options.hidden_old:
                    extra.append(("old_DCF", True))
                self.add_model_to_graph(spec, mess.file_name, extra)
                for rec in mess.records:
                    self.mess.append({"file": f"models/{mess.file_name}", "ticker": c.ticker, "version": v, **rec})
                if bug_fields:
                    node = f"cell:{c.ticker}:v{v}:{bug_fields['sheet']}!{bug_fields['cell']}"
                    self.bugs.append(
                        Bug(
                            id=f"bug-{len(self.bugs) + 1:02d}",
                            type=bug_type,
                            artifact="model",
                            ticker=c.ticker,
                            version=v,
                            quarter=q,
                            file=f"models/{mess.file_name}",
                            node=node,
                            description=bug_fields["description"],
                            expected=bug_fields["expected"],
                            sheet=bug_fields["sheet"],
                            cell=bug_fields["cell"],
                        )
                    )
        # One duplicated file, a common habit ("Copy of ...")
        key = self.rng.choice(sorted(self.file_of))
        src = models_dir / self.file_of[key]
        dup = models_dir / f"Copy of {self.file_of[key]}"
        shutil.copyfile(src, dup)
        self.mess.append(
            {
                "file": f"models/{dup.name}",
                "ticker": key[0],
                "version": key[1],
                "type": "duplicate_file",
                "description": f"Identical copy of {src.name}.",
            }
        )

    # ---------------- portfolio ----------------

    def cell_node(self, t: str, v: int, cell_id: str) -> str:
        return f"cell:{t}:v{v}:{cell_id}"

    def add_email(self, *, day, sender, to, subject, body, attachments=(), cites=(), attaches=None) -> str:
        n = len(self.emails) + 1
        eid = f"email:{n}"
        self.emails.append(
            {
                "id": eid,
                "date": day,
                "from": self.email_addr(sender),
                "to": [self.email_addr(x) for x in to],
                "subject": subject,
                "body": body,
                "attachments": list(attachments),
            }
        )
        g = self.g
        g.node(eid, "Email", subject=subject, date=day)
        g.edge(eid, "AUTHORED_BY", f"person:{sender}")
        for x in to:
            g.edge(eid, "SENT_TO", f"person:{x}")
        if attaches:
            g.edge(eid, "ATTACHES", attaches)
        for node, value in cites:
            g.edge(eid, "CITES", node, quoted_value=_r(value))
        return eid

    def run_portfolio(self) -> dict[str, Any]:
        g = self.g
        pm, trader, ops = self.by_role("Portfolio Manager"), self.by_role("Trader"), self.by_role("Operations")
        risk, ir, coo = self.by_role("Risk Manager"), self.by_role("Investor Relations"), self.by_role("COO")
        n_positions = int(self.fund["positions"])
        min_upside = self.limits["min_upside_to_hold_pct"] / 100
        cash = float(self.fund["nav_usd"])
        holdings: dict[str, int] = {}
        trades: list[dict] = []
        positions: list[dict] = []
        prev_nav = float(self.fund["nav_usd"])
        sector_of = {c.ticker: c.sector for c in self.companies}
        name_of = {c.ticker: c.name for c in self.companies}
        docs_dir = self.out / "documents"
        memo_jobs: list[tuple] = []  # buy memos, written after the loop so the bug can go in any of them
        later = range(1, len(self.quarters))  # quarters with a previous model version and open positions
        breach_qi = self.bug_rng.choice(later) if later else None
        unapproved_qi = self.bug_rng.choice(later) if later else None
        stale_qi = self.bug_rng.choice(later) if later else None
        unapproved_done = stale_done = False
        result: dict[str, Any] = {"navs": {}}

        for qi, q in enumerate(self.quarters):
            v = qi + 1
            qend = quarter_end(q)
            px = {t: self.market[t][q] for t in self.market}
            nav = cash + sum(sh * px[t] for t, sh in holdings.items())
            target = {t: self.specs[(t, v)].value(TARGET_PRICE) for t in self.market}
            upside = {t: self.specs[(t, v)].value(UPSIDE) for t in self.market}

            # Analysts send updated models to the PM
            for c in self.companies:
                t = c.ticker
                prev_target = self.specs[(t, v - 1)].value(TARGET_PRICE) if v > 1 else None
                subj, body = docs.model_update_email(
                    ticker=t, version=v, target=target[t], upside=upside[t], prev_target=prev_target
                )
                self.add_email(
                    day=qend,
                    sender=self.analyst_for(c.sector),
                    to=[pm],
                    subject=subj,
                    body=body,
                    attachments=[f"models/{self.file_of[(t, v)]}"],
                    attaches=f"wbv:{t}:v{v}",
                    cites=[(self.cell_node(t, v, TARGET_PRICE), target[t]), (self.cell_node(t, v, UPSIDE), upside[t])],
                )

            # Decisions
            decisions: list[dict] = []
            ranked = sorted(self.market, key=lambda t: upside[t], reverse=True)
            if qi == 0:
                picks = [t for t in ranked if upside[t] >= 0.08][:n_positions]
                if len(picks) < 5:
                    picks = ranked[:5]
                w0 = min(TARGET_WEIGHT, INVESTED_TARGET / len(picks))
                for t in picks:
                    decisions.append(dict(ticker=t, action="buy", weight=w0, rationale="Initiate: upside above hurdle"))
            else:
                for t in sorted(holdings):
                    w = holdings[t] * px[t] / nav
                    if upside[t] < min_upside:
                        decisions.append(
                            dict(ticker=t, action="sell", weight=0.0, rationale="Exit: upside below hold rule")
                        )
                    elif w > TRIM_ABOVE:
                        decisions.append(
                            dict(
                                ticker=t,
                                action="trim",
                                weight=TARGET_WEIGHT - 0.01,
                                rationale="Trim: position above sizing rule",
                            )
                        )
                    elif upside[t] > 0.30 and w < 0.09:
                        decisions.append(
                            dict(ticker=t, action="add", weight=ADD_WEIGHT, rationale="Add: upside widened")
                        )
                    else:
                        decisions.append(dict(ticker=t, action="hold", weight=w, rationale="Hold: thesis intact"))
                held_after = len([d for d in decisions if d["action"] != "sell"])
                new = [t for t in ranked if t not in holdings and upside[t] > 0.10][: max(0, n_positions - held_after)]
                committed = sum(d["weight"] for d in decisions if d["action"] != "sell")
                spare = INVESTED_TARGET - committed
                if new and spare > 0.04:
                    w_new = min(TARGET_WEIGHT, spare / len(new))
                    for t in new:
                        decisions.append(dict(ticker=t, action="buy", weight=w_new, rationale="Initiate: new idea"))

            breach_trade_ticker = None
            if qi == breach_qi and self.plant_bugs:
                live = [d for d in decisions if d["action"] != "sell"]
                if live:
                    d = max(live, key=lambda d: upside[d["ticker"]])
                    d.update(action="add", weight=BREACH_WEIGHT, rationale="High conviction: size up")
                    breach_trade_ticker = d["ticker"]

            # Execute: sells first to free cash
            trade_day = _shift(qend, 5)
            decisions.sort(key=lambda d: (d["action"] != "sell", d["ticker"]))
            for d in decisions:
                t = d["ticker"]
                did = g.node(
                    f"decision:{q}:{t}",
                    "Decision",
                    action=d["action"],
                    rationale=d["rationale"],
                    quarter=q,
                    target_weight=_r(d["weight"], 4),
                )
                g.edge(did, "JUSTIFIED_BY", f"wbv:{t}:v{v}")
                g.edge(did, "MADE_BY", f"person:{pm}")
                g.edge(did, "CITES", self.cell_node(t, v, UPSIDE), quoted_value=_r(upside[t]))
                current = holdings.get(t, 0)
                if d["action"] == "sell":
                    delta = -current
                elif d["action"] in ("buy", "add", "trim"):
                    delta = int(d["weight"] * nav / px[t]) - current
                    delta = min(delta, int(cash / px[t]))
                else:
                    delta = 0
                if delta == 0:
                    continue
                side = "buy" if delta > 0 else "sell"
                trade = self._trade(trades, q, trade_day, t, side, delta, px[t], decision=did, version=v)
                cash -= delta * px[t]
                holdings[t] = current + delta
                if holdings[t] == 0:
                    del holdings[t]
                subj, body = docs.trade_instruction_email(ticker=t, side=side, shares=delta)
                self.add_email(day=_shift(qend, 4), sender=pm, to=[trader], subject=subj, body=body)
                subj, body = docs.execution_email(ticker=t, side=side, shares=delta, price=px[t])
                self.add_email(day=trade_day, sender=trader, to=[ops, pm], subject=subj, body=body)
                w_after = holdings.get(t, 0) * px[t] / nav
                if t == breach_trade_ticker and side == "buy" and w_after > self.limits["max_single_name_pct"] / 100:
                    self.bugs.append(
                        Bug(
                            id=f"bug-{len(self.bugs) + 1:02d}",
                            type="limit_breach",
                            artifact="trade",
                            ticker=t,
                            quarter=q,
                            node=trade,
                            file="portfolio/trades.csv",
                            description=(
                                f"Buy takes {t} to {w_after:.1%} of NAV, above the "
                                f"{self.limits['max_single_name_pct']:.0f}% single-name limit."
                            ),
                            expected="Pre-trade check blocks or resizes the order",
                        )
                    )
                if d["action"] == "buy":
                    memo_jobs.append((docs_dir, q, v, t, d, target[t], upside[t], px[t]))

            # if the chosen quarter has no open positions, the unapproved trade moves to the next one
            due = unapproved_qi is not None and qi >= unapproved_qi and not unapproved_done
            if due and holdings and self.plant_bugs:
                unapproved_done = True
                traded = {tr["ticker"] for tr in trades if tr["quarter"] == q}
                choices = [t for t in sorted(holdings) if t not in traded] or sorted(holdings)
                t = self.bug_rng.choice(choices)
                delta = max(1, int(0.005 * nav / px[t]))
                trade = self._trade(trades, q, trade_day, t, "buy", delta, px[t], decision=None, version=None)
                cash -= delta * px[t]
                holdings[t] += delta
                subj, body = docs.execution_email(ticker=t, side="buy", shares=delta, price=px[t])
                self.add_email(day=trade_day, sender=trader, to=[ops], subject=subj, body=body)
                self.bugs.append(
                    Bug(
                        id=f"bug-{len(self.bugs) + 1:02d}",
                        type="trade_without_approval",
                        artifact="trade",
                        ticker=t,
                        quarter=q,
                        node=trade,
                        file="portfolio/trades.csv",
                        description=f"Buy of {delta:,} {t} has no decision or PM instruction behind it.",
                        expected="Every trade links to an approved decision",
                    )
                )

            # Positions and exposure
            nav = cash + sum(sh * px[t] for t, sh in holdings.items())
            exposure_rows, sector_w = [], {}
            for t in sorted(holdings):
                mv = holdings[t] * px[t]
                w = mv / nav
                pid = g.node(f"position:{t}:{q}", "Position", shares=holdings[t], market_value=_r(mv, 2), weight=_r(w))
                g.edge(pid, "IN_COMPANY", f"company:{t}")
                g.edge(pid, "COUNTS_AGAINST", "limit:max_single_name")
                g.edge(pid, "COUNTS_AGAINST", "limit:max_sector")
                for tr in trades:
                    if tr["quarter"] == q and tr["ticker"] == t:
                        g.edge(f"trade:{tr['trade_id']}", "CHANGES", pid)
                positions.append(
                    dict(
                        quarter=q,
                        ticker=t,
                        sector=sector_of[t],
                        shares=holdings[t],
                        price=px[t],
                        market_value=round(mv, 2),
                        weight=round(w, 6),
                    )
                )
                sector_w[sector_of[t]] = sector_w.get(sector_of[t], 0) + w
                exposure_rows.append(
                    dict(
                        kind="name",
                        key=t,
                        weight=round(w, 6),
                        limit=self.limits["max_single_name_pct"] / 100,
                        breach=w > self.limits["max_single_name_pct"] / 100,
                    )
                )
            for s, w in sorted(sector_w.items()):
                exposure_rows.append(
                    dict(
                        kind="sector",
                        key=s,
                        weight=round(w, 6),
                        limit=self.limits["max_sector_pct"] / 100,
                        breach=w > self.limits["max_sector_pct"] / 100,
                    )
                )
            exposure_rows.append(
                dict(
                    kind="cash",
                    key="cash",
                    weight=round(cash / nav, 6),
                    limit=self.limits["min_cash_pct"] / 100,
                    breach=cash / nav < self.limits["min_cash_pct"] / 100,
                )
            )
            _write_csv(self.out / "portfolio" / f"exposure_{q}.csv", exposure_rows)
            breaches = [f"{r['key']} at {r['weight']:.1%}" for r in exposure_rows if r["breach"]]
            top_sector = max(sector_w, key=sector_w.get) if sector_w else "none"
            subj, body = docs.risk_email(
                quarter=q, breaches=breaches, top_sector=top_sector, top_sector_weight=sector_w.get(top_sector, 0.0)
            )
            self.add_email(
                day=_shift(qend, 6),
                sender=risk,
                to=[pm],
                subject=subj,
                body=body,
                attachments=[f"portfolio/exposure_{q}.csv"],
            )

            # Committee note
            rows = [
                dict(
                    ticker=d["ticker"],
                    action=d["action"],
                    target=target[d["ticker"]],
                    upside=upside[d["ticker"]],
                    rationale=d["rationale"],
                )
                for d in decisions
            ]
            note_path = docs_dir / "committee_notes" / f"{q}_committee.md"
            note_path.parent.mkdir(parents=True, exist_ok=True)
            note_path.write_text(
                docs.committee_note(
                    quarter=q,
                    date=_shift(qend, 3),
                    rows=rows,
                    attendees=[self.people[x]["name"] for x in (pm, coo, risk)],
                )
            )
            nid = g.node(
                f"doc:committee_note:{q}",
                "Document",
                kind="committee_note",
                path=f"documents/committee_notes/{note_path.name}",
            )
            g.edge(nid, "AUTHORED_BY", f"person:{coo}")
            for d in decisions:
                t = d["ticker"]
                g.edge(nid, "CITES", self.cell_node(t, v, TARGET_PRICE), quoted_value=_r(target[t]))
                g.edge(nid, "CITES", self.cell_node(t, v, UPSIDE), quoted_value=_r(upside[t]))

            # Investor letter (the stale-number bug moves on to the next quarter if this one has no holdings)
            plant_stale = stale_qi is not None and qi >= stale_qi and not stale_done and bool(holdings)
            stale_done = (
                self._letter(
                    docs_dir, qi, q, v, holdings, px, nav, prev_nav, target, upside, name_of, ir, pm, plant_stale
                )
                or stale_done
            )
            result["navs"][q] = round(nav, 2)
            prev_nav = nav

        memo_bug_at = self.bug_rng.randrange(len(memo_jobs)) if memo_jobs and self.plant_bugs else None
        for i, job in enumerate(memo_jobs):
            self._memo(*job, plant_bug=i == memo_bug_at)

        _write_csv(self.out / "portfolio" / "trades.csv", trades)
        _write_csv(self.out / "portfolio" / "positions.csv", positions)
        (self.out / "portfolio" / "risk_limits.json").write_text(json.dumps(self.limits, indent=2))
        result["trades"] = len(trades)
        return result

    def _trade(self, trades, q, day, t, side, delta, price, decision, version) -> str:
        n = len(trades) + 1
        trades.append(
            dict(
                trade_id=n,
                date=day,
                quarter=q,
                ticker=t,
                side=side,
                shares=abs(delta),
                price=price,
                notional=round(abs(delta) * price, 2),
                decision_id=decision or "",
                model_version=f"wbv:{t}:v{version}" if version else "",
                trader=self.by_role("Trader"),
            )
        )
        tid = self.g.node(f"trade:{n}", "Trade", side=side, shares=abs(delta), price=price, date=day)
        self.g.edge(tid, "EXECUTED_BY", f"person:{self.by_role('Trader')}")
        if decision:
            self.g.edge(decision, "RESULTED_IN", tid)
        return tid

    def _memo(self, docs_dir, q, v, t, d, target, upside, price, plant_bug: bool) -> None:
        spec = self.specs[(t, v)]
        c = next(c for c in self.companies if c.ticker == t)
        analyst = self.analyst_for(c.sector)
        quoted_upside = upside + 0.10 if plant_bug else upside
        text = docs.memo(
            name=c.name,
            ticker=t,
            sector=c.sector,
            date=_shift(quarter_end(q), 3),
            author=self.people[analyst]["name"],
            file_name=self.file_of[(t, v)],
            version=v,
            target=target,
            price=price,
            upside=quoted_upside,
            growth_y1=spec.value("Inputs!D14"),
            margin_y5=spec.value("Inputs!H15"),
            wacc=spec.value("Inputs!C24"),
            tg=spec.value("Inputs!C25"),
            weight=d["weight"],
        )
        path = docs_dir / "memos" / f"{q}_{t}_initiation.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        g = self.g
        mid = g.node(f"doc:memo:{q}_{t}", "Document", kind="memo", path=f"documents/memos/{path.name}")
        g.edge(mid, "AUTHORED_BY", f"person:{analyst}")
        g.edge(mid, "ABOUT", f"company:{t}")
        for cell_id in (TARGET_PRICE, "Inputs!D14", "Inputs!H15", "Inputs!C24", "Inputs!C25"):
            g.edge(mid, "CITES", self.cell_node(t, v, cell_id), quoted_value=_r(spec.value(cell_id)))
        g.edge(mid, "CITES", self.cell_node(t, v, UPSIDE), quoted_value=_r(quoted_upside))
        if plant_bug:
            self.bugs.append(
                Bug(
                    id=f"bug-{len(self.bugs) + 1:02d}",
                    type="memo_model_mismatch",
                    artifact="document",
                    ticker=t,
                    version=v,
                    quarter=q,
                    file=f"documents/memos/{path.name}",
                    node=mid,
                    description=f"Memo states upside of {quoted_upside:.1%}; the model it cites shows {upside:.1%}.",
                    expected=f"{upside:.4f}",
                )
            )

    def _letter(
        self, docs_dir, qi, q, v, holdings, px, nav, prev_nav, target, upside, name_of, ir, pm, plant_stale
    ) -> bool:
        """Write the quarter's investor letter; returns True if it carries the stale-number bug."""
        g = self.g
        top = sorted(holdings, key=lambda t: holdings[t] * px[t], reverse=True)[:5]
        # A stale number is only a bug if the model moved: a target that changed by a cent between
        # versions would be "stale" in name only, and no reviewer should be expected to flag it.
        moved = [
            t
            for t in top
            if v > 1 and abs(target[t] - self.specs[(t, v - 1)].value(TARGET_PRICE)) >= STALE_MIN_MOVE * abs(target[t])
        ]
        stale = self.bug_rng.choice(moved) if plant_stale and self.plant_bugs and moved else None
        rows, cites = [], []
        for t in top:
            ver = v - 1 if t == stale else v
            spec = self.specs[(t, ver)]
            tp, up = spec.value(TARGET_PRICE), spec.value(UPSIDE)
            rows.append(dict(name=name_of[t], ticker=t, weight=holdings[t] * px[t] / nav, target=tp, upside=up))
            cites += [(self.cell_node(t, ver, TARGET_PRICE), tp), (self.cell_node(t, ver, UPSIDE), up)]
        path = docs_dir / "investor_letters" / f"{q}_letter.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        letter_day = _shift(quarter_end(q), 20)
        path.write_text(
            docs.investor_letter(
                fund=self.fund["name"],
                quarter=q,
                date=letter_day,
                nav=nav,
                nav_change=nav / prev_nav - 1,
                holdings=rows,
                author=self.people[ir]["name"],
            )
        )
        lid = g.node(
            f"doc:investor_letter:{q}",
            "Document",
            kind="investor_letter",
            path=f"documents/investor_letters/{path.name}",
        )
        g.edge(lid, "AUTHORED_BY", f"person:{ir}")
        for t in top:
            g.edge(lid, "ABOUT", f"company:{t}")
        for node, val in cites:
            g.edge(lid, "CITES", node, quoted_value=_r(val))
        self.add_email(
            day=_shift(letter_day, -2),
            sender=ir,
            to=[pm],
            subject=f"{q} letter draft",
            body="Draft letter attached for your review.",
            attachments=[f"documents/investor_letters/{path.name}"],
        )
        if stale:
            self.bugs.append(
                Bug(
                    id=f"bug-{len(self.bugs) + 1:02d}",
                    type="stale_number_in_document",
                    artifact="document",
                    ticker=stale,
                    version=v,
                    quarter=q,
                    file=f"documents/investor_letters/{path.name}",
                    node=lid,
                    description=(
                        f"Letter quotes the {stale} target and upside from model v{v - 1} "
                        f"({self.specs[(stale, v - 1)].value(TARGET_PRICE):.2f}); "
                        f"the current v{v} target is {target[stale]:.2f}."
                    ),
                    expected=f"{target[stale]:.4f}",
                )
            )
        return stale is not None

    # ---------------- answer key ----------------

    def finalize(self, portfolio: dict[str, Any]) -> dict[str, Any]:
        g = self.g
        key_cells = (TARGET_PRICE, UPSIDE)
        for bug in self.bugs:
            if bug.artifact == "model":
                down = g.downstream(bug.node)
                bug.impact = sorted(n for n in down if not n.startswith("cell:") or n.endswith(key_cells))
        ak = self.out / "answer_key"
        ak.mkdir(parents=True, exist_ok=True)
        g.write(ak / "graph.json")
        (ak / "bugs.json").write_text(json.dumps([asdict(b) for b in self.bugs], indent=2))
        (ak / "mess.json").write_text(json.dumps(self.mess, indent=2))
        comms = self.out / "comms"
        comms.mkdir(parents=True, exist_ok=True)
        with open(comms / "emails.jsonl", "w", encoding="utf-8") as f:
            for e in sorted(self.emails, key=lambda e: (e["date"], int(e["id"].split(":")[1]))):
                f.write(json.dumps(e) + "\n")
        manifest = {
            "generator": "tieout.synth",
            "seed": self.seed,
            "bugs_planted": self.plant_bugs,
            "universe": self.universe,
            "fund": self.fund["name"],
            "quarters": self.quarters,
            "fx_source": self.fx_provider,
            "companies": [
                {
                    "ticker": c.ticker,
                    "name": c.name,
                    "sector": c.sector,
                    "fictional": c.fictional,
                    "provider": c.provider,
                    "fallbacks": c.fallbacks,
                    "data_notes": c.data_notes,
                }
                for c in self.companies
            ],
            "files": {f"models/{name}": f"wbv:{t}:v{v}" for (t, v), name in sorted(self.file_of.items())},
            "counts": {
                "workbooks": len(self.file_of),
                "bugs": len(self.bugs),
                "mess": len(self.mess),
                "emails": len(self.emails),
                "trades": portfolio["trades"],
                "graph_nodes": len(g.nodes),
                "graph_edges": len(g.edges),
            },
            "nav_by_quarter": portfolio["navs"],
            "notes": [
                "All people, decisions, emails and documents are fictional.",
                "Seed-universe companies and their figures are fictional."
                if self.universe == "seed"
                else "Company financials come from SEC EDGAR; growth, WACC and international share are synthetic.",
                "Workbooks store formulas without cached values; recalculate to read values.",
                "Tools under test must not read answer_key/.",
            ],
        }
        (ak / "manifest.json").write_text(json.dumps(manifest, indent=2))
        return manifest

    def run(self) -> dict[str, Any]:
        if self.out.exists() and any(self.out.iterdir()):
            raise SystemExit(f"{self.out} is not empty; choose a new --out folder")
        self.out.mkdir(parents=True, exist_ok=True)
        self.setup_graph()
        self.build_models()
        portfolio = self.run_portfolio()
        return self.finalize(portfolio)


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("")
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def generate(
    out: Path, seed: int = 7, universe: str = "seed", root: Path | None = None, plant_bugs: bool = True
) -> dict[str, Any]:
    return Generator(Path(out), seed, universe, root, plant_bugs=plant_bugs).run()
