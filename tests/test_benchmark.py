import json
from pathlib import Path

from tieout.synth.benchmark import run_benchmark

ROOT = Path(__file__).resolve().parents[1]


def test_benchmark_splits(tmp_path):
    index = run_benchmark(tmp_path / "bench", dev=1, test=1, clean=1, root=ROOT)
    assert index["splits"]["dev"]["seeds"] == [1]
    assert index["splits"]["test"]["seeds"] == [101]
    assert index["splits"]["clean"]["seeds"] == [201]
    assert index["bug_counts"]["clean"] == {}
    assert sum(index["bug_counts"]["dev"].values()) == 11
    lines = [json.loads(x) for x in (tmp_path / "bench" / "bugs.jsonl").read_text().splitlines()]
    assert len(lines) == 22 and {x["split"] for x in lines} == {"dev", "test"}
    assert (tmp_path / "bench" / "index.json").exists()
