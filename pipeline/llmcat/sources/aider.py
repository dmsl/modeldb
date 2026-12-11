"""Aider polyglot (YAML)

How it is fetched (file): YAML file from the aider GitHub repo.
"""
from __future__ import annotations

import yaml

from ..parsing import AxisSpec, Row, ParseResult, num, _one


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    data = yaml.safe_load(_one(files, ".yml"))
    if not isinstance(data, list):
        raise ValueError("polyglot leaderboard is not a list")
    lo, hi = src["expect"]["score_range"]
    axes = {
        "pass_rate_2": AxisSpec("aider_polyglot", "pass_rate_2", "full_benchmark", True, lo=lo, hi=hi,
                                description="Percent of exercises solved after two attempts (the headline number)"),
        "pass_rate_1": AxisSpec("aider_polyglot", "pass_rate_1", "alternate_scoring", False, lo=lo, hi=hi),
        "percent_cases_well_formed": AxisSpec("aider_polyglot", "percent_cases_well_formed", "derived", False, lo=lo, hi=hi),
        "total_cost": AxisSpec("aider_polyglot", "total_cost", "derived", False, higher_is_better=False),
    }
    cols, rows, errors, dates = set(), [], [], []
    for i, r in enumerate(data):
        if not isinstance(r, dict):
            errors.append(f"[{i}] not a mapping")
            continue
        cols |= set(r)
        name = str(r.get("model") or "").strip()
        if not name:
            errors.append(f"[{i}] no model")
            continue
        date = str(r.get("date")) if r.get("date") else None
        dates.append(date or "")
        raw = {k: (str(v) if not isinstance(v, (int, float, str, bool, type(None))) else v) for k, v in r.items()}
        rows.append(Row(raw_ref=f"[{i}] {r.get('dirname', '')}", raw=raw, name=name, run_date=date,
                        protocol=r.get("edit_format"), scores={k: num(r.get(k)) for k in axes}))
    return ParseResult(rows, axes, cols, errors, data_date=max(dates) if dates else None)
