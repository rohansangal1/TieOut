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

    synth = sub.add_parser("synth", help="Generate the Fake Capital synthetic firm")
    synth.add_argument("--out", type=Path, default=Path("data/synthetic/fake_capital"))
    synth.add_argument("--seed", type=int, default=7)
    synth.add_argument(
        "--universe",
        choices=["seed", "real"],
        default="seed",
        help="seed = fictional companies (offline); real = pulled EDGAR data",
    )

    args = parser.parse_args(argv)
    if args.command == "pull":
        from tieout.data import edgar, holdings, macro, prices

        steps = {"edgar": edgar.pull, "holdings": holdings.pull, "prices": prices.pull, "macro": macro.pull}
        for name in steps if args.source == "all" else [args.source]:
            steps[name]()
    elif args.command == "synth":
        from tieout.synth.generate import generate

        manifest = generate(args.out, seed=args.seed, universe=args.universe)
        print(json.dumps(manifest["counts"], indent=2))
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
