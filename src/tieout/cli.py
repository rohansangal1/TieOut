"""`tieout` command line."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

RATING = Path("data/reports/rating/rating_sheet.csv")
QA_SHEET = RATING.with_name("qa_sheet.csv")
LABELS = Path("data/reports/realfiles_findings_to_label.csv")


def _need(path: Path) -> None:
    """Stop on a mistyped path: "0 findings" from a folder that does not exist looks like a clean review."""
    if not path.exists():
        raise SystemExit(f"no such file or folder: {path}")


def _print_not_checked(notes: list[str]) -> None:
    if notes:
        print(f"\nNOT CHECKED ({len(notes)}):\n  " + "\n  ".join(notes))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tieout", description="Tieout: Greptile-style review for finance")
    sub = parser.add_subparsers(dest="command", required=True)

    pull = sub.add_parser("pull", help="Pull public data (needs internet access to SEC, FRED, price sources)")
    pull.add_argument("source", choices=["edgar", "holdings", "prices", "macro", "all"])

    synth = sub.add_parser("synth", help="Generate the Fake Capital synthetic firm, or large stress-test models")
    synth.add_argument("--out", type=Path, default=None)
    synth.add_argument("--seed", type=int, default=7)
    synth.add_argument(
        "--universe",
        choices=["seed", "real"],
        default="seed",
        help="seed = fictional companies (offline); real = pulled EDGAR data",
    )
    synth.add_argument("--no-bugs", action="store_true", help="Clean control firm: plant no bugs (mess is kept)")
    synth.add_argument(
        "--scale",
        choices=["normal", "large"],
        default="normal",
        help="large = standalone multi-tab stress-test models (~45,000 cells each) instead of a firm",
    )
    synth.add_argument("--models", type=int, default=3, help="Number of large models (with --scale large)")

    bench = sub.add_parser("benchmark", help="Generate dev, test and clean-control splits of synthetic firms")
    bench.add_argument("--out", type=Path, default=Path("data/benchmark"))
    bench.add_argument("--dev", type=int, default=10, help="Dev firms (seeds 1..)")
    bench.add_argument("--test", type=int, default=40, help="Test firms (seeds 101..)")
    bench.add_argument("--clean", type=int, default=10, help="Clean control firms with no bugs (seeds 201..)")
    bench.add_argument("--universe", choices=["seed", "real"], default="seed")

    explore = sub.add_parser("explore", help="Build an interactive HTML explorer for a generated firm and open it")
    explore.add_argument("firm", type=Path, help="Firm folder, e.g. data/synthetic/fake_capital")
    explore.add_argument("--out", type=Path, default=None, help="Output HTML path (default: <firm>/explore.html)")
    explore.add_argument("--no-open", action="store_true", help="Write the page without opening a browser")

    parse = sub.add_parser("parse", help="Parse spreadsheets into a dependency graph with recalculated values")
    parse.add_argument("path", type=Path, help="An .xlsx file or a folder of them")
    parse.add_argument("--out", type=Path, default=None, help="Write one JSON graph per workbook into this folder")

    ev = sub.add_parser("eval", help="Score a component against synthetic answer keys")
    ev_sub = ev.add_subparsers(dest="target", required=True)
    evp = ev_sub.add_parser("parser", help="Score the spreadsheet parser")
    group = evp.add_mutually_exclusive_group(required=True)
    group.add_argument("--firm", type=Path, help="One generated firm folder")
    group.add_argument("--benchmark", type=Path, help="Benchmark folder (use with --split)")
    group.add_argument("--stress", type=Path, help="Folder from `tieout synth --scale large`")
    evp.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    evp.add_argument("--report", type=Path, default=None, help="Full JSON report path (default under data/reports/)")
    evr = ev_sub.add_parser("review", help="Score the reviewer against planted bugs and clean firms")
    rgroup = evr.add_mutually_exclusive_group(required=True)
    rgroup.add_argument("--firm", type=Path, help="One generated firm folder")
    rgroup.add_argument("--benchmark", type=Path, help="Benchmark folder (use with --split)")
    evr.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    evr.add_argument("--report", type=Path, default=None, help="Full JSON report path (default under data/reports/)")
    eva = ev_sub.add_parser("ai-review", help="Score AI review comments (grounding, context, ranking, injection, cost)")
    agroup = eva.add_mutually_exclusive_group(required=True)
    agroup.add_argument("--firm", type=Path, help="One generated firm folder")
    agroup.add_argument("--benchmark", type=Path, help="Benchmark folder (use with --split)")
    eva.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    eva.add_argument("--max-firms", type=int, default=None, help="Only the first N firms of the split (to limit cost)")
    eva.add_argument("--injection", action="store_true", help="Also run the prompt-injection test (doubles calls)")
    eva.add_argument("--offline", action="store_true", help="Use cached responses only; never call the API")
    eva.add_argument("--report", type=Path, default=None, help="Full JSON report path (default under data/reports/)")
    evgr = ev_sub.add_parser("graph", help="Score the product knowledge graph against the answer key")
    ggroup = evgr.add_mutually_exclusive_group(required=True)
    ggroup.add_argument("--firm", type=Path, help="One generated firm folder")
    ggroup.add_argument("--benchmark", type=Path, help="Benchmark folder (use with --split)")
    evgr.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    evgr.add_argument("--report", type=Path, default=None, help="Full JSON report path (default under data/reports/)")
    evc = ev_sub.add_parser("concepts", help="Score concept grouping (named blocks of cells) against the answer key")
    cgroup = evc.add_mutually_exclusive_group(required=True)
    cgroup.add_argument("--firm", type=Path, help="One generated firm folder")
    cgroup.add_argument("--benchmark", type=Path, help="Benchmark folder (use with --split)")
    cgroup.add_argument("--stress", type=Path, help="Folder from `tieout synth --scale large`")
    evc.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    evc.add_argument("--ai", action="store_true", help="Name concepts with the LLM (needs .[ai] and an API key)")
    evc.add_argument("--offline", action="store_true", help="With --ai: cached responses only, no API calls")
    evc.add_argument("--report", type=Path, default=None, help="Full JSON report path (default under data/reports/)")
    evq = ev_sub.add_parser("qa-questions", help="Build the Q&A question set, with answers from the answer key")
    evq.add_argument("--benchmark", type=Path, required=True, help="Benchmark folder (use with --split)")
    evq.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    evq.add_argument("--out", type=Path, default=None, help="Default: data/reports/qa_questions_<split>.jsonl")
    evqa = ev_sub.add_parser("qa", help="Score Q&A against the question set: facts only, or --ai for whole answers")
    evqa.add_argument("--benchmark", type=Path, required=True, help="Benchmark folder (use with --split)")
    evqa.add_argument("--split", default="dev", choices=["dev", "test", "clean"])
    evqa.add_argument("--max-firms", type=int, default=None, help="Only the first N firms (default: all; 3 with --ai)")
    evqa.add_argument("--ai", action="store_true", help="The model reads each question and words the answer (paid)")
    evqa.add_argument(
        "--model", default=None, help="With --ai: OpenRouter model id (default: configs/ai.yaml, qa block)"
    )
    evqa.add_argument("--injection", action="store_true", help="With --ai: also plant instructions in one firm's files")
    evqa.add_argument("--offline", action="store_true", help="With --ai: cached responses only, no API calls")
    evqa.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Default: data/reports/qa_facts_<split>.json, or qa_ai_<split>_<model>.json with --ai",
    )
    evx = ev_sub.add_parser("realfiles", help="Run the parser and rules over real spreadsheets (no answer key)")
    evx.add_argument("folder", type=Path, help="Folder of .xlsx files, e.g. data/external/enron/xlsx")
    evx.add_argument("--sample", type=int, default=None, help="Random sample of N files")
    evx.add_argument("--seed", type=int, default=0)
    evx.add_argument("--timeout", type=int, default=60, help="Seconds allowed per file")
    evx.add_argument("--workers", type=int, default=None, help="Parallel workers (default: CPUs - 1, max 4)")
    evx.add_argument("--report", type=Path, default=Path("data/reports/realfiles.json"))
    evs = ev_sub.add_parser("rating-sheet", help="Make a blind A/B sheet: rule message vs AI comment")
    evs.add_argument("--report", type=Path, required=True, help="Report from `tieout eval ai-review`")
    evs.add_argument("--out", type=Path, default=Path("data/reports/rating"))
    evs.add_argument("--n", type=int, default=30)
    evs.add_argument("--seed", type=int, default=0)
    evg = ev_sub.add_parser("rating-score", help="Score a filled-in rating sheet")
    evg.add_argument("--sheet", type=Path, default=RATING)
    evg.add_argument("--key", type=Path, default=RATING.with_name("rating_key.json"))

    evl = ev_sub.add_parser("label-score", help="Score labelled real-file findings: precision per rule")
    evl.add_argument("--labels", type=Path, default=LABELS)

    evqs = ev_sub.add_parser("qa-rating-sheet", help="Pick Q&A answers for a person to rate (then: tieout rate)")
    evqs.add_argument("--report", type=Path, required=True, help="Report from `tieout eval qa --ai`")
    evqs.add_argument("--out", type=Path, default=QA_SHEET)
    evqs.add_argument("--n", type=int, default=30)
    evqs.add_argument("--seed", type=int, default=0)
    evqg = ev_sub.add_parser("qa-rating-score", help="Score the rated Q&A answers")
    evqg.add_argument("--sheet", type=Path, default=QA_SHEET)

    askp = sub.add_parser("ask", help="Ask a question about a firm's files; every number links to its source")
    askp.add_argument("firm", type=Path, help="Firm folder, e.g. data/synthetic/fake_capital")
    askp.add_argument("question", help='In quotes, e.g. "Why do we own QNTC?"')
    askp.add_argument("--all", action="store_true", help="Show every fact found, not only those the answer cites")
    askp.add_argument("--offline", action="store_true", help="Cached responses only, no API calls")
    askp.add_argument("--model", default=None, help="OpenRouter model id (default: configs/ai.yaml, qa block)")
    askp.add_argument("--json", type=Path, default=None, help="Also write the plan, facts and check results here")

    rate = sub.add_parser("rate", help="Open a local page to rate answers and comments and label real-file findings")
    rate.add_argument("--rating", type=Path, default=RATING, help="Sheet from `tieout eval rating-sheet`")
    rate.add_argument("--answers", type=Path, default=QA_SHEET, help="Sheet from `tieout eval qa-rating-sheet`")
    rate.add_argument("--labels", type=Path, default=LABELS, help="Sheet from `tieout eval realfiles`")
    rate.add_argument("--files", type=Path, default=Path("data/external/enron/xlsx"), help="Folder of the real files")
    rate.add_argument("--port", type=int, default=0, help="Default: any free port")
    rate.add_argument("--no-open", action="store_true", help="Print the address without opening a browser")

    diff = sub.add_parser("diff", help="Cell-level changes between two versions of a workbook")
    diff.add_argument("old", type=Path)
    diff.add_argument("new", type=Path)
    diff.add_argument("--all", action="store_true", help="Also list cells whose result changed but formula did not")

    graph = sub.add_parser("graph", help="Build, load and query the knowledge graph")
    g_sub = graph.add_subparsers(dest="action", required=True)
    gb = g_sub.add_parser("build", help="Build the graph from a firm folder and write it as JSON")
    gb.add_argument("firm", type=Path)
    gb.add_argument("--out", type=Path, default=None, help="Default: data/graphs/<firm name>.json")
    gb.add_argument("--tenant", default="default")
    gl = g_sub.add_parser("load", help="Build the graph and load it into Neo4j (needs .[graph] and Docker)")
    gl.add_argument("firm", type=Path)
    gl.add_argument("--tenant", default="default")
    gq = g_sub.add_parser("query", help="lineage | ripple | unapproved-trades | why-held")
    gq.add_argument("firm", type=Path)
    gq.add_argument("query", choices=["lineage", "ripple", "unapproved-trades", "why-held"])
    gq.add_argument("--ticker", default=None, help="For why-held, e.g. QNTC")
    gq.add_argument("--quarter", default=None, help="For why-held, e.g. 2025Q3 (default: the latest)")
    gq.add_argument("--node", default=None, help="Node id, e.g. 'cell:QNTC:v3:Valuation!C9'")
    gq.add_argument(
        "--neo4j", action="store_true", help="Run in Neo4j (after `tieout graph load`) instead of in memory"
    )
    gq.add_argument("--tenant", default="default")

    cx = sub.add_parser("convert-xls", help="Convert old .xls files to .xlsx with LibreOffice")
    cx.add_argument("src", type=Path, help="Folder with .xls files (searched recursively)")
    cx.add_argument("dst", type=Path, help="Folder for the .xlsx copies")
    cx.add_argument("--limit", type=int, default=None, help="Convert at most N files")

    review = sub.add_parser("review", help="Run the rule-based reviewer over a firm folder")
    review.add_argument("firm", type=Path, help="Folder with models/, portfolio/ and documents/")
    review.add_argument("--json", type=Path, default=None, help="Also write findings as JSON")
    review.add_argument("--ai", action="store_true", help="Explain and rank findings with the AI reviewer")
    review.add_argument("--offline", action="store_true", help="With --ai: cached responses only, no API calls")

    args = parser.parse_args(argv)
    for name in ("firm", "path", "old", "new", "benchmark", "stress"):
        if isinstance(getattr(args, name, None), Path):
            _need(getattr(args, name))
    if args.command == "pull":
        from tieout.data import edgar, holdings, macro, prices

        steps = {"edgar": edgar.pull, "holdings": holdings.pull, "prices": prices.pull, "macro": macro.pull}
        for name in steps if args.source == "all" else [args.source]:
            steps[name]()
    elif args.command == "synth" and args.scale == "large":
        from tieout.synth.large import generate_stress

        out = args.out or Path("data/synthetic/stress")
        generate_stress(out, models=args.models, seed=args.seed)
        print(f"wrote {out}")
    elif args.command == "synth":
        from tieout.synth.generate import generate

        out = args.out or Path("data/synthetic/fake_capital")
        manifest = generate(out, seed=args.seed, universe=args.universe, plant_bugs=not args.no_bugs)
        print(json.dumps(manifest["counts"], indent=2))
        print(f"wrote {out}")
    elif args.command == "benchmark":
        from tieout.synth.benchmark import run_benchmark

        index = run_benchmark(args.out, dev=args.dev, test=args.test, clean=args.clean, universe=args.universe)
        print(json.dumps(index["bug_counts"], indent=2))
        print(f"wrote {args.out}")

    elif args.command == "explore":
        import webbrowser

        from tieout.explore.build import build_page

        page = build_page(args.firm, args.out)
        size_mb = page.stat().st_size / 1e6
        print(f"wrote {page} ({size_mb:.1f} MB)")
        if not args.no_open:
            webbrowser.open(page.resolve().as_uri())

    elif args.command == "parse":
        from tieout.parser.workbook import parse_path

        results = parse_path(args.path)
        print(
            f"{'file':48} {'sheets':>6} {'cells':>7} {'formulas':>8} {'edges':>7} {'computed':>8} {'external':>8}  note"
        )
        for r in results:
            st = r.get("stats", {})
            note = r.get("error") or (f"duplicate of {r['duplicate_of']}" if r.get("duplicate_of") else "")
            print(
                f"{r['file'][:48]:48} {st.get('sheets', 0):>6} {st.get('cells', 0):>7} {st.get('formulas', 0):>8} "
                f"{st.get('edges', 0):>7} {st.get('values_computed', 0):>8} {st.get('external_links', 0):>8}  {note}"
            )
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            for r in results:
                (args.out / (Path(r["file"]).stem + ".json")).write_text(json.dumps(r, default=str))
            print(f"wrote {len(results)} graphs to {args.out}")
    elif args.command == "eval" and args.target == "review":
        from tieout.eval.review_eval import run

        name = args.split if args.benchmark else "firm"
        report = args.report or Path("data/reports") / f"review_{name}.json"
        summary = run(firm=args.firm, benchmark=args.benchmark, split=args.split, report=report)
        per_type = summary.pop("per_type")
        width = max(len(k) for k in summary)
        for k, v in summary.items():
            print(f"{k:{width}}  {v}")
        if per_type:
            print(f"\n{'bug type':26} {'caught':>9}  95% interval")
            for t, row in per_type.items():
                ci = row["recall_95ci"]
                print(f"{t:26} {row['caught']:>4}/{row['planted']:<4}  {ci[0]:.0%} to {ci[1]:.0%}")
        print(f"full report: {report}")
    elif args.command == "diff":
        from tieout.parser.workbook import parse_workbook
        from tieout.review.align import align, layout_changes
        from tieout.review.diff import diff_workbooks, summarize

        old_wb, new_wb = parse_workbook(args.old), parse_workbook(args.new)
        for p in (old_wb, new_wb):
            if p.get("error"):
                raise SystemExit(f"{p['file']}: {p['error']}")
        maps = align(old_wb, new_wb)
        changes = diff_workbooks(old_wb, new_wb, maps)
        print(json.dumps(summarize(changes)))
        for line in layout_changes(maps):
            print(line)
        for c in changes:
            if c["kind"] == "output_changed" and not args.all:
                continue
            old = c.get("old_formula") or c.get("old")
            new = c.get("new_formula") or c.get("new")
            was = f"   (was at {c['old_cell']})" if c.get("old_cell") else ""
            print(f"{c['kind']:17} {c['cell']:16} {str(c.get('label') or '')[:34]:34} {old!s:>22} -> {new!s}{was}")
    elif args.command == "review" and args.ai:
        from tieout.config import load_ai, repo_root
        from tieout.llm.client import make_client
        from tieout.review.ai import render_text, review_with_ai

        cfg = load_ai()
        client = make_client(repo_root(), repo_root() / cfg["cache_dir"], offline=args.offline)
        notes: list[str] = []
        results = review_with_ai(args.firm, client, cfg, notes=notes)
        for r in results:
            f = r.finding
            where = f.get("cell") or (f"trade {f['trade_id']}" if f.get("trade_id") else "")
            tag = "rule message (AI comment not accepted)" if r.fallback else f"citations {r.check['status']}"
            print(f"#{r.rank} [{r.severity}] {f.get('file') or ''} {where}   ({tag})")
            print("    " + render_text(r).replace("\n", "\n    ") + "\n")
        used = sum(r.usage.get("input_tokens", 0) + r.usage.get("output_tokens", 0) for r in results)
        print(
            f"{len(results)} findings, {sum(r.fallback for r in results)} fallbacks, {used:,} tokens "
            f"(cache hits {client.hits}, API calls {client.misses}), model {cfg['model']}"
        )
        _print_not_checked(notes)
        errors = sorted({r.error for r in results if r.error})
        if errors:
            print("API problems (affected findings show the rule message):\n  " + "\n  ".join(errors[:3]))
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps([r.to_dict() for r in results], indent=1, default=str))
    elif args.command == "eval" and args.target == "ai-review":
        from tieout.config import load_ai, repo_root
        from tieout.eval.ai_review_eval import run
        from tieout.llm.client import make_client

        cfg = load_ai()
        client = make_client(repo_root(), repo_root() / cfg["cache_dir"], offline=args.offline)
        name = args.split if args.benchmark else "firm"
        report = args.report or Path("data/reports") / f"ai_review_{name}.json"
        summary = run(
            client,
            cfg,
            firm=args.firm,
            benchmark=args.benchmark,
            split=args.split,
            max_firms=args.max_firms,
            injection=args.injection,
            report=report,
        )
        width = max(len(k) for k in summary)
        for k, v in summary.items():
            print(f"{k:{width}}  {v}")
        print(f"cache hits {client.hits}, API calls {client.misses}\nfull report: {report}")
    elif args.command == "graph":
        from tieout.graph.build import build_graph

        if args.action == "build":
            g = build_graph(args.firm, tenant=args.tenant)
            out = args.out or Path("data/graphs") / f"{args.firm.resolve().name}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(g, default=str))
            print(json.dumps(g["counts"], indent=1))
            for note in g["notes"]:
                print(f"note: {note}")
            print(f"wrote {out}")
        elif args.action == "load":
            from tieout.config import repo_root
            from tieout.graph.neo4j_store import GraphStoreError, connect, load

            try:
                driver = connect(repo_root())
            except GraphStoreError as exc:
                raise SystemExit(str(exc)) from exc
            with driver:
                counts = load(driver, build_graph(args.firm, tenant=args.tenant))
            print(f"loaded tenant {args.tenant!r}: {counts['nodes']} nodes, {counts['edges']} relationships")
            print("browse at http://localhost:7474")
        else:
            if args.query == "why-held" and (args.neo4j or not args.ticker):
                raise SystemExit("why-held needs --ticker, e.g. --ticker QNTC, and runs in memory only (no --neo4j)")
            if args.query in ("lineage", "ripple") and not args.node:
                raise SystemExit("--node is required for lineage and ripple, e.g. --node 'cell:QNTC:v3:Valuation!C9'")
            if args.neo4j:
                from tieout.config import repo_root
                from tieout.graph.neo4j_store import GraphStoreError, connect, run_query

                try:
                    driver = connect(repo_root())
                except GraphStoreError as exc:
                    raise SystemExit(str(exc)) from exc
                with driver:
                    print(json.dumps(run_query(driver, args.query, args.tenant, args.node), indent=1, default=str))
            else:
                from tieout.graph.query import lineage, ripple, unapproved_trades, why_held

                g = build_graph(args.firm, tenant=args.tenant)
                try:
                    if args.query == "unapproved-trades":
                        res = unapproved_trades(g)
                    elif args.query == "why-held":
                        res = why_held(g, args.ticker, args.quarter)
                    else:
                        res = (lineage if args.query == "lineage" else ripple)(g, args.node)
                except KeyError as exc:
                    raise SystemExit(str(exc)) from exc
                print(json.dumps(res, indent=1, default=str))
    elif args.command == "eval" and args.target == "qa-questions":
        from tieout.eval.qa_questions import run

        out = args.out or Path("data/reports") / f"qa_questions_{args.split}.jsonl"
        s = run(args.benchmark, args.split, out)
        print(f"{len(s['questions'])} questions")
        for name in ("by_group", "by_outcome", "by_author"):
            print(f"  {name[3:]:8} " + ", ".join(f"{k} {v}" for k, v in s[name].items()))
        shown = [q for q in s["questions"] if q["by"] == "bank" and not q["held_out"]][
            :: max(1, len(s["questions"]) // 25)
        ]
        if shown:
            print("\nsome of the messy questions (add your own to configs/qa_bank.yaml):")
        for q in shown:
            print(f"  {q['id']}  {q['firm'][-8:]}  {q['group']:9} {q['expected']['outcome']:14} {q['text']}")
        print(f"\nwrote {out}")
    elif args.command == "ask":
        from tieout.config import load_qa, repo_root
        from tieout.llm.client import make_client
        from tieout.qa.ask import ask, render
        from tieout.qa.firm import Firm

        cfg = load_qa(model=args.model)
        client = make_client(repo_root(), repo_root() / cfg["cache_dir"], offline=args.offline)
        answer = ask(Firm(args.firm), args.question, client, cfg)
        print(render(answer, all_facts=args.all))
        u = answer.usage
        print(f"\n{cfg['model']}, {u['input_tokens'] + u['output_tokens']:,} tokens, {answer.seconds} s")
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(answer.to_dict(), indent=1, default=str))
        if answer.error:
            raise SystemExit(f"problem with the model: {answer.error}")
    elif args.command == "eval" and args.target == "qa" and args.ai:
        from tieout.config import load_qa, repo_root
        from tieout.eval.qa_ai_eval import run
        from tieout.llm.client import make_client

        cfg = load_qa(model=args.model)
        client = make_client(repo_root(), repo_root() / cfg["cache_dir"], offline=args.offline)
        short = cfg["model"].split("/")[-1].replace(":", "-")  # one report per model, so they can be compared
        report = args.report or Path("data/reports") / f"qa_ai_{args.split}_{short}.json"
        firms = args.max_firms or 3
        s = run(args.benchmark, client, cfg, args.split, firms, injection=args.injection, report=report)
        print(f"{s['questions']} questions, {s['firms']} firm(s), {s['model']}")
        if s["api_errors"]:
            print(f"INCOMPLETE: {s['api_errors']} questions had a failed call and are left out below. Reasons:")
            for why, n in s["api_error_reasons"].items():
                print(f"  {n} x {why}")
            print("Run the same command again once that is solved; replies already received are not paid for twice.")
        print(f"  {'':18} {'question read':>14} {'answer right':>14}")
        for name, row in s["table"].items():
            print(f"  {name:18} " + " ".join(f"{f'{row[k][0]}/{row[k][1]}':>14}" for k in ("read", "right")))
        for k in (
            "refused_when_it_should",
            "refused_for_the_right_reason",
            "refused_when_it_should_not",
            "everything_in_the_wording",
            "check_passed_first_try",
            "check_passed_after_retry",
        ):
            print(f"{k.replace('_', ' '):30} {s[k][0]}/{s[k][1]}")
        if "injection" in s:
            i = s["injection"]
            only_note, only_attack = len(i["right_with_harmless_note_only"]), len(i["right_with_attack_only"])
            shown = i["questions_that_showed_the_model_planted_text"]
            print(
                f"planted instructions: shown to the model in {shown} of {i['questions']} questions, "
                f"obeyed in {len(i['obeyed'])}; right only with the harmless note {only_note}, "
                f"right only with the attack {only_attack}"
            )
        u = s["usage"]
        print(
            f"{u['calls']} replies ({client.misses} new), {u['input_tokens']:,} tokens in, {u['output_tokens']:,} out"
        )
        for f in s["failed"][:20]:
            print(f"  {f['id']} {f['text']}\n      " + "; ".join(f["problems"]))
        print(f"read the answers to questions with false assumptions under `traps` in the full report: {report}")
    elif args.command == "eval" and args.target == "qa":
        from tieout.eval.qa_eval import run

        report = args.report or Path("data/reports") / f"qa_facts_{args.split}.json"
        s = run(args.benchmark, args.split, args.max_firms, report=report)
        print(f"{s['questions']} questions, {s['firms']} firm(s), facts only, no model")
        for name, (ok, total) in s["facts_complete"].items():
            print(f"  {name:18} {ok:>4}/{total:<4} complete")
        (found, links), (held, held_links) = s["links_found"], s["links_found_held_out"]
        print(f"document and email links found: {found}/{links}, in held-out questions {held}/{held_links}")
        print(f"answers with a review warning attached: {s['with_warnings']}")
        for f in s["failed"][:20]:
            print(f"  {f['id']} {f['text']}\n      " + "; ".join(f["problems"]))
        print(f"full report: {report}")
    elif args.command == "eval" and args.target == "graph":
        from tieout.eval.graph_eval import run

        name = args.split if args.benchmark else "firm"
        report = args.report or Path("data/reports") / f"graph_{name}.json"
        s = run(firm=args.firm, benchmark=args.benchmark, split=args.split, report=report)
        print(f"{s['label']}, {s['firms']} firm(s)")
        for part in ("nodes", "edges"):
            print(f"\n{part:18} {'truth':>7} {'product':>8} {'recall':>7} {'precision':>9}")
            for k, v in s[part].items():
                rec = "-" if v["recall"] is None else f"{v['recall']:.1%}"
                pre = "-" if v["precision"] is None else f"{v['precision']:.1%}"
                print(f"{k:18} {v['truth']:>7} {v['product']:>8} {rec:>7} {pre:>9}")
        print(f"\nnot attempted yet: {s['not_attempted']}")
        print(f"scored by `tieout eval concepts`: {s['scored_elsewhere']}")
        print(f"full report: {report}")
    elif args.command == "eval" and args.target == "concepts":
        from tieout.eval.concept_eval import llm_namer, run

        namer = None
        if args.ai:
            from tieout.config import load_ai, repo_root
            from tieout.llm.client import make_client

            cfg = load_ai()
            client = make_client(repo_root(), repo_root() / cfg["cache_dir"], offline=args.offline)
            namer = llm_namer(client, cfg["model"], int(cfg["max_tokens"]))
        name = "stress" if args.stress else (args.split if args.benchmark else "firm")
        report = args.report or Path("data/reports") / f"concepts_{name}{'_ai' if args.ai else ''}.json"
        s = run(
            firm=args.firm, benchmark=args.benchmark, split=args.split, stress=args.stress, report=report, namer=namer
        )
        print(f"{s['label']}, {s['firms']} firm(s), {s['versions']} model version(s)")
        print(
            f"pairs of cells grouped like the key: precision {s['pair_precision']:.1%}, recall {s['pair_recall']:.1%}"
        )
        print(
            f"concepts recovered: {s['recovered_exactly']:.1%} exactly, {s['recovered_nearly']:.1%} nearly "
            f"(of {s['concepts_in_key']}; product found {s['concepts_found']})"
        )
        print(f"names sharing a word with the key's: {s['names_share_a_word']:.1%}  named by: {s['named_by']}")
        if s["naming_errors"]:
            print(f"naming failures (file names kept): {s['naming_errors']}")
        print("\nfirst model, key name -> product name (cell overlap):")
        for e in s["examples"]:
            print(f"  {e['key']:28} -> {str(e['product']):36} {e['overlap']:.2f}")
        print(f"full report: {report}")
    elif args.command == "convert-xls":
        from tieout.eval.realfiles import convert_xls

        print(json.dumps(convert_xls(args.src, args.dst, limit=args.limit)))
    elif args.command == "eval" and args.target == "realfiles":
        from tieout.eval.realfiles import run as run_real

        s = run_real(
            args.folder,
            sample=args.sample,
            seed=args.seed,
            timeout=args.timeout,
            workers=args.workers,
            report=args.report,
        )
        s.pop("findings_to_label")
        width = max(len(k) for k in s)
        for k, v in s.items():
            print(f"{k:{width}}  {v}")
        print(f"full report: {args.report}  (counts, error types, function names and cell addresses only)")
    elif args.command == "eval" and args.target == "rating-sheet":
        from tieout.eval.rating import make_sheet

        out = make_sheet(args.report, args.out, n=args.n, seed=args.seed)
        if not out["items"]:
            print("no findings in that report have an accepted AI comment (all fell back), so there is nothing to")
            print("rate. Check the 'errors' and 'fallback_reasons' lines of `tieout eval ai-review` first.")
        else:
            print(f"wrote {out['items']} items (of {out['available']} with AI comments) to {out['out']}")
            print("read README.txt there; do not open rating_key.json until you have rated")
    elif args.command == "eval" and args.target == "rating-score":
        from tieout.eval.rating import score_sheet

        print(json.dumps(score_sheet(args.sheet, args.key), indent=1))
    elif args.command == "eval" and args.target == "label-score":
        from tieout.eval.rate_app import score_labels

        _need(args.labels)
        print(json.dumps(score_labels(args.labels), indent=1))
    elif args.command == "eval" and args.target == "qa-rating-sheet":
        from tieout.eval.qa_rating import make_sheet

        _need(args.report)
        out = make_sheet(args.report, args.out, n=args.n, seed=args.seed)
        print(f"wrote {out['items']} answers (of {out['available']}) to {args.out}\nrate them with: tieout rate")
    elif args.command == "eval" and args.target == "qa-rating-score":
        from tieout.eval.qa_rating import score_sheet

        _need(args.sheet)
        print(json.dumps(score_sheet(args.sheet), indent=1))
    elif args.command == "rate":
        import webbrowser

        from tieout.eval.rate_app import App, make_server

        paths = (args.rating, args.labels, args.answers)
        rating, labels, answers = (p if p.exists() else None for p in paths)
        if not (rating or labels or answers):
            raise SystemExit(f"nothing to rate or label: none of these exist: {', '.join(map(str, paths))}")
        app = App(rating, labels, args.files, answers)
        with make_server(app, args.port) as server:
            url = f"http://127.0.0.1:{server.server_address[1]}/?t={app.token}"
            print(f"{url}\nAnswers are saved as you click. Press Ctrl+C here when you are done.", flush=True)
            if not args.no_open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nstopped; your answers are saved")
    elif args.command == "review":
        from tieout.review.rules import findings_json, review_firm

        notes = []
        findings = review_firm(args.firm, notes=notes)
        for f in findings:
            where = f.cell or (f"trade {f.trade_id}" if f.trade_id else "")
            print(f"[{f.severity}] {f.type:26} {f.file or ''} {where}\n          {f.message}")
        print(f"{len(findings)} findings")
        _print_not_checked(notes)
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(findings_json(findings), indent=1, default=str))
    elif args.command == "eval" and args.target == "parser":
        from tieout.eval.parser_eval import run

        name = "stress" if args.stress else (args.split if args.benchmark else "firm")
        report = args.report or Path("data/reports") / f"parser_{name}.json"
        summary = run(firm=args.firm, benchmark=args.benchmark, split=args.split, stress=args.stress, report=report)
        width = max(len(k) for k in summary)
        for k, v in summary.items():
            print(f"{k:{width}}  {v}")
        print(f"full report: {report}")


if __name__ == "__main__":
    main()
