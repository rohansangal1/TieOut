"""Paths and config loading shared by the CLI, pullers and generator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


def repo_root(start: Path | None = None) -> Path:
    """Walk up from `start` (default: cwd) to the folder holding pyproject.toml."""
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / "pyproject.toml").exists() and (folder / "configs").is_dir():
            return folder
    return here


def load_yaml(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_universe(root: Path | None = None) -> dict[str, Any]:
    return load_yaml(repo_root(root) / "configs" / "universe.yaml")


def load_fund(root: Path | None = None) -> dict[str, Any]:
    return load_yaml(repo_root(root) / "configs" / "fund.yaml")


def load_ai(root: Path | None = None) -> dict[str, Any]:
    """AI reviewer settings (configs/ai.yaml) with defaults."""
    path = repo_root(root) / "configs" / "ai.yaml"
    cfg = {"model": "anthropic/claude-sonnet-5.5", "max_tokens": 2000, "retries": 1, "cache_dir": "data/cache/llm"}
    if path.exists():
        cfg.update(load_yaml(path))
    return cfg


def load_qa(root: Path | None = None, model: str | None = None) -> dict[str, Any]:
    """Q&A settings: the reviewer's, with whatever the `qa` block of configs/ai.yaml overrides. `model` replaces the
    configured one. The `free` block applies only to models whose id ends in ":free"."""
    cfg = load_ai(root)
    own = cfg.pop("qa", None) or {}
    free = own.pop("free", None) or {}
    cfg = {**cfg, "model": "anthropic/claude-sonnet-5.6", **own, **({"model": model} if model else {})}
    return {**cfg, **free} if cfg["model"].endswith(":free") else cfg


def dotenv_value(key: str, root: Path | None = None) -> str | None:
    """Read KEY from the repo's git-ignored .env file, if present (no extra dependency)."""
    path = repo_root(root) / ".env"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key:
            return value.strip().strip('"').strip("'") or None
    return None


def raw_dir(root: Path | None = None) -> Path:
    return repo_root(root) / "data" / "raw"
