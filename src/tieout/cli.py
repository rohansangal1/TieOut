"""`tieout` command line."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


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

    args = parser.parse_args(argv)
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
