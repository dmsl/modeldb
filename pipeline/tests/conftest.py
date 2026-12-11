"""Shared test helpers. Tests never touch the network: fetches are replaced by fixtures."""
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from llmcat import config, pull  # noqa: E402
from llmcat.fetch import FetchResult  # noqa: E402

NOW = datetime(2026, 11, 5, 3, 0, tzinfo=timezone.utc)


def bfcl_csv(rows):
    head = "Rank,Overall Acc,Model,Model Link,Total Cost ($),Live Acc,Organization,License\n"
    return (head + "".join(f"{i+1},{r[1]},{r[0]},{r[2]},1.0,{r[3]},{r[4]},x\n" for i, r in enumerate(rows))).encode()


def aider_yml(rows):
    return yaml.safe_dump([{"dirname": f"d{i}", "model": m, "edit_format": ef, "pass_rate_2": p, "pass_rate_1": p / 2,
                            "percent_cases_well_formed": 100.0, "total_cost": 1.0, "date": d}
                           for i, (m, ef, p, d) in enumerate(rows)]).encode()


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A private copy of automated/ (registry + seed) with fetches answered from a dict."""
    root = tmp_path / "automated"
    root.mkdir()
    shutil.copytree(ROOT / "seed", root / "seed")
    reg = yaml.safe_load((ROOT / "sources.yaml").read_text())
    reg["sources"] = [s for s in reg["sources"] if s["id"] in ("bfcl", "aider", "swebench")]
    for s in reg["sources"]:
        s["expect"]["rows"] = [1, 100000]
        s["expect"].pop("max_upstream_age_days", None)
    (root / "sources.yaml").write_text(yaml.safe_dump(reg))
    monkeypatch.setenv("LLMMS_AUTOMATED_HOME", str(root))
    monkeypatch.delenv("LLMMS_DATA_DIR", raising=False)
    monkeypatch.delenv("LLMMS_REVIEW_DB", raising=False)
    paths = config.default_paths()
    paths.ensure()

    answers = {}

    def fake_fetch(src, client, cache):
        a = answers.get(src["id"])
        if a is None:
            from llmcat.http import FetchError
            raise FetchError("no fixture (simulated network failure)")
        if isinstance(a, Exception):
            raise a
        if src.get("key_env"):
            import os
            from llmcat.fetch import SourceDisabled
            names = [src["key_env"]] if isinstance(src["key_env"], str) else src["key_env"]
            if not any(os.environ.get(n) for n in names):
                raise SourceDisabled(f"needs an API key in ${src['key_env']} (not set)")
        files, note = a
        return FetchResult(files=dict(files), requests=[{"url": "fixture://" + src["id"], "status": 200, "duration_s": 0.0}],
                           revision="fixture", upstream_date="2026-11-01", url="fixture://" + src["id"], note=note)

    monkeypatch.setattr(pull, "fetch_source", fake_fetch)

    class Env:
        pass

    e = Env()
    e.root, e.paths, e.answers, e.reg = root, paths, answers, reg

    def swe(results):
        return ({"leaderboards.json": json.dumps({"leaderboards": [{"name": "Verified", "results": results}]}).encode()}, None)

    e.swe = swe
    return e


def run(env, **kw):
    from llmcat.pipeline import run as _run
    kw.setdefault("client", object())
    kw.setdefault("now", NOW)
    kw.setdefault("force", True)
    return _run(env.paths, log=lambda *a: None, **kw)


def db(path):
    import sqlite3
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c
