"""Build the evaluation benchmark: dev, test and clean-control splits of synthetic firms.

Seed ranges are fixed so everyone builds the same benchmark:
  dev    seeds 1..        look at these freely while building
  test   seeds 101..      score only at checkpoints; never tune while looking at them
  clean  seeds 201..      no planted bugs; anything flagged here is a false alarm
"""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from tieout import __version__
from tieout.synth.generate import generate

SPLITS = {
    "dev": {"start": 1, "plant_bugs": True},
    "test": {"start": 101, "plant_bugs": True},
    "clean": {"start": 201, "plant_bugs": False},
}


def run_benchmark(
    out: Path,
    dev: int = 10,
    test: int = 40,
    clean: int = 10,
    universe: str = "seed",
    root: Path | None = None,
) -> dict[str, Any]:
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; choose a new --out folder")
    out.mkdir(parents=True, exist_ok=True)
    sizes = {"dev": dev, "test": test, "clean": clean}
    index: dict[str, Any] = {
        "tieout_version": __version__,
        "universe": universe,
        "splits": {},
        "bug_counts": {},
        "mess_counts": {},
        "notes": [
            "Score the test split only at checkpoints. Do not tune prompts or code while looking at it.",
            "Every flag raised on the clean split is a false alarm.",
            "Tools under test must not read any answer_key/ folder.",
        ],
    }
    started = time.monotonic()
    with open(out / "bugs.jsonl", "w", encoding="utf-8") as bug_index:
        for split, cfg in SPLITS.items():
            seeds = list(range(cfg["start"], cfg["start"] + sizes[split]))
            firms, bug_types, mess_types = [], Counter(), Counter()
            for seed in seeds:
                firm = f"{split}/firm_{seed:03d}"
                generate(out / firm, seed=seed, universe=universe, root=root, plant_bugs=cfg["plant_bugs"])
                firms.append(firm)
                for bug in json.loads((out / firm / "answer_key" / "bugs.json").read_text()):
                    bug_types[bug["type"]] += 1
                    bug_index.write(json.dumps({"split": split, "seed": seed, "firm": firm, **bug}) + "\n")
                for item in json.loads((out / firm / "answer_key" / "mess.json").read_text()):
                    mess_types[item["type"]] += 1
                print(f"benchmark: {firm} ({time.monotonic() - started:.0f}s)")
            index["splits"][split] = {"seeds": seeds, "firms": firms, "bugs_planted": cfg["plant_bugs"]}
            index["bug_counts"][split] = dict(sorted(bug_types.items()))
            index["mess_counts"][split] = dict(sorted(mess_types.items()))
    (out / "index.json").write_text(json.dumps(index, indent=2))
    return index
