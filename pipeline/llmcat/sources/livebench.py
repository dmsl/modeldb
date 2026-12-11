"""LiveBench (table + categories)

How it is fetched (browser): Scraped: a headless browser opens livebench.ai and keeps the CSV/JSON files the page loads.

AS DODGEY AS IT SOUNDS THIS IS A PRETTY STANDARD WAY TO GET DATA THAT'S PUBLICALY AVAILABLE 
"""
from __future__ import annotations

import csv
import io
import json

from ..parsing import AxisSpec, Row, ParseResult, num, slug, _get


LIVEBENCH_CATS = {"if": "instruction_following", "instruction_following": "instruction_following"}


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    table = _get(files, "table").decode("utf-8-sig")
    # LiveBench 2.0 adds non-category keys such as "_overall_weights" (a dict, not a task list)
    cats = {k: v for k, v in json.loads(_get(files, "categories")).items()
            if not k.startswith("_") and isinstance(v, list)}
    release =(ctx.get("revision") or "").replace("_", "-") or None
    reader = csv.DictReader(io.StringIO(table))
    cols = set(reader.fieldnames or [])
    tasks_in_table = [c for c in (reader.fieldnames or []) if c != "model"]
    lo, hi = src["expect"]["score_range"]
    axes, task_cat, errors = {}, {}, []
    for cat, tasks in cats.items():
        b = "livebench_" + LIVEBENCH_CATS.get(slug(cat), slug(cat))
        axes[f"{b}/average"] = AxisSpec(b, "average", "full_benchmark", True, lo=lo, hi=hi, release=release,
                                         description=f"Mean of the {cat} tasks")
        for t in tasks:
            task_cat[t] = b
            axes[f"{b}/{t}"] = AxisSpec(b, t, "sub_slice", False, lo=lo, hi=hi, release=release)
    axes["livebench/global_average"] = AxisSpec("livebench", "global_average", "derived", False, lo=lo, hi=hi,
                                                release=release, description="Mean of the category averages")
    for t in tasks_in_table:
        if t not in task_cat:
            errors.append(f"task {t} is in the table but in no category")
    rows = []
    for i, r in enumerate(reader, start=2):
        name = (r.get("model") or "").strip()
        if not name:
            errors.append(f"line {i}: no model name")
            continue
        scores, cat_means = {}, {}
        for cat, tasks in cats.items():
            b = "livebench_" + LIVEBENCH_CATS.get(slug(cat), slug(cat))
            vals = [num(r.get(t)) for t in tasks]
            for t, v in zip(tasks, vals):
                scores[f"{b}/{t}"] = v
            # a category average needs every task; otherwise it is missing (never a partial mean)
            mean = sum(vals) / len(vals) if vals and all(v is not None for v in vals) else None
            scores[f"{b}/average"] = mean
            cat_means[b] = mean
        vals = list(cat_means.values())
        scores["livebench/global_average"] = sum(vals) / len(vals) if vals and all(v is not None for v in vals) else None
        rows.append(Row(raw_ref=f"table line {i}", raw=r, name=name, scores=scores, run_date=release))
    return ParseResult(rows, axes, cols, errors, data_date=release)
