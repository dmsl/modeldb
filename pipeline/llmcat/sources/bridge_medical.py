"""BRIDGE medical leaderboard (YLab-Open): 87 clinical text tasks.

How it is fetched (file): the JSON files behind the Hugging Face Space YLab-Open/BRIDGE-Medical-Leaderboard
(leaderboards/<setting>_leaderboard.json), pinned to the Space's commit. The Space shows them as a
table; we read the files it reads. MIT (Space).

Each file is one prompting setting (zero-shot, chain-of-thought, few-shot) in pandas "split by column"
form: {column: {row index: value}}. Zero-shot is primary; the other settings are alternate scorings.
"Average Performance" is BRIDGE's mean over its tasks (0-100) and is the benchmark's headline number;
single tasks are kept as sub-slices.

COMMENTS TO BE REVIEWED 
"""
from __future__ import annotations

import json

from ..parsing import AxisSpec, ParseResult, Row, num, slug

SETTINGS = {"Zero-Shot": ("zero_shot", True), "CoT": ("cot", False), "Few-Shot": ("few_shot", False)}
INFO = ("T", "Model", "Model: Domain", "Model: License", "Model: Accessibility", "Size (B)", "Model: Size Range")


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    lo, hi = src["expect"]["score_range"]
    axes, rows, cols, errors = {}, [], set(), []
    for fname, blob in sorted(files.items()):
        setting = next((s for s in SETTINGS if fname.startswith(s)), None)
        if not setting:
            errors.append(f"unexpected file {fname}")
            continue
        tag, primary = SETTINGS[setting]
        d = json.loads(blob)
        cols |= set(d)
        if "Model" not in d or "Average Performance" not in d:
            errors.append(f"{fname}: no Model or Average Performance column")
            continue
        tasks = [c for c in d if c not in INFO and c != "Average Performance"]
        k_avg = f"{tag}/average"
        axes[k_avg] = AxisSpec("bridge_medical", f"average_performance/{tag}",
                               "full_benchmark" if primary else "alternate_scoring", primary, lo=lo, hi=hi,
                               description=f"Mean over BRIDGE's clinical tasks, {setting} prompting")
        if primary:
            for t in tasks:
                axes[f"{tag}/{t}"] = AxisSpec("bridge_medical", f"{slug(t)}/{tag}", "sub_slice", False, lo=lo, hi=hi,
                                              description=f"BRIDGE task {t}, {setting}")
        for idx, model in d["Model"].items():
            name = str(model or "").strip()
            if not name:
                errors.append(f"{fname} row {idx}: no model")
                continue
            scores = {k_avg: num(d["Average Performance"].get(idx))}
            if primary:
                scores |= {f"{tag}/{t}": num(d[t].get(idx)) for t in tasks}
            raw = {c: d[c].get(idx) for c in INFO if c in d} | {"Average Performance": d["Average Performance"].get(idx),
                                                                  "setting": setting}
            rows.append(Row(raw_ref=f"{fname} index {idx}", raw=raw, name=name, params_b=num(d.get("Size (B)", {}).get(idx)),
                            scores=scores))
    return ParseResult(rows, axes, cols, errors, data_date=(ctx.get("upstream_date") or "")[:10] or None)
