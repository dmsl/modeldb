"""Paths and registry loading.

Every path can be moved with an environment variable, so the same code runs in the
repo (tests, local runs) and on a server.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent.parent  # automated/


@dataclass
class Paths:
    root: Path
    snapshots: Path
    build: Path
    releases: Path
    state_dir: Path
    cache: Path
    seed: Path
    registry: Path

    @property
    def state_db(self) -> Path:
        return self.state_dir / "state.sqlite"

    @property
    def review_db(self) -> Path:
        return Path(os.environ.get("LLMMS_REVIEW_DB", self.state_dir / "review.sqlite"))

    @property
    def current(self) -> Path:
        return self.build / "current.sqlite"

    def ensure(self) -> None:
        for p in (self.snapshots, self.build, self.releases, self.state_dir, self.cache):
            p.mkdir(parents=True, exist_ok=True)


def default_paths(root: Path | None = None) -> Paths:
    root = Path(root or os.environ.get("LLMMS_AUTOMATED_HOME", HERE))
    data = Path(os.environ.get("LLMMS_DATA_DIR", root))
    build = data / "build"
    return Paths(
        root=root,
        snapshots=data / "snapshots",
        build=build,
        releases=build / "releases",
        state_dir=data / "state",
        cache=data / "cache",
        seed=root / "seed",
        registry=Path(os.environ.get("LLMMS_REGISTRY", root / "sources.yaml")),
    )


def load_registry(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        reg = yaml.safe_load(f)
    ids = [s["id"] for s in reg["sources"]]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate source id in registry")
    for s in reg["sources"]:
        for key in ("id", "name", "publisher", "url", "licence", "method", "how", "fetch", "schedule", "parser", "expect"):
            if key not in s:
                raise ValueError(f"source {s.get('id')}: missing {key}")
        if s["method"] not in ("api", "file", "browser", "scrape"):  # browser and scrape = scraped from a page
            raise ValueError(f"source {s['id']}: bad method {s['method']}")
        if s["schedule"] not in ("daily", "weekly"):
            raise ValueError(f"source {s['id']}: bad schedule {s['schedule']}")
        s.setdefault("enabled", True)
        s.setdefault("benchmarks", {})
    return reg


SCHEDULE_SECONDS = {"daily": 86400, "weekly": 7 * 86400}
