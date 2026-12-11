"""LMArena (arena-catalog JSON)

How it is fetched (file): JSON files from the GitHub repo lmarena/arena-catalog (stale since Dec 2025; replaced by lmarena_hf).
"""
from __future__ import annotations

import json

from ..parsing import AxisSpec, Row, ParseResult, num, _get


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    lo, hi = src["expect"]["score_range"]
    axes, rows, cols, errors = {}, [], set(), []
    for fname, label, primary_cls in (("text_style_control", "elo_style_control", "full_benchmark"),
                                      ("text", "elo", "alternate_scoring")):
        data = json.loads(_get(files, fname + "."))
        cols |= set(data)
        if "full" not in data:
            errors.append(f"{fname}: no 'full' category")
        by_model: dict[str, dict] = {}
        for cat, models in data.items():
            key = f"{label}/{cat}"
            is_full = cat == "full"
            axes[key] = AxisSpec("lmarena_text", key,
                                 axis_class=primary_cls if is_full else "sub_slice",
                                 primary=is_full and label == "elo_style_control",
                                 lo=lo, hi=hi,
                                 description=f"Arena rating, category {cat}" + (", style control" if "style" in label else ""))
            for model, v in models.items():
                by_model.setdefault(model, {})[cat] = v
        for model, cats in by_model.items():
            scores = {f"{label}/{c}": num(v.get("rating")) if isinstance(v, dict) else None for c, v in cats.items()}
            rows.append(Row(raw_ref=f"{fname}.json:{model}", raw={"model": model, **cats}, name=model, scores=scores))
    return ParseResult(rows, axes, cols, errors, data_date=ctx.get("upstream_date"))
