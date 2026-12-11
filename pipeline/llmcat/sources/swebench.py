"""SWE-bench (leaderboards.json)

How it is fetched (file): JSON file from the SWE-bench website repo on GitHub.
"""
from __future__ import annotations

import json

from ..parsing import AxisSpec, Row, ParseResult, num, slug, _one


SWE_BOARDS = {"verified": "swe_bench_verified", "lite": "swe_bench_lite", "test": "swe_bench_full",
              "multilingual": "swe_bench_multilingual", "multimodal": "swe_bench_multimodal"}


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    data = json.loads(_one(files, ".json"))
    cols = set(data)
    lo, hi = src["expect"]["score_range"]
    axes, rows, errors, dates = {}, [], [], []
    for b in data.get("leaderboards", []):
        bname = str(b.get("name", ""))
        bid = SWE_BOARDS.get(bname.lower(), "swe_bench_" + slug(bname))
        axes[f"{bid}/resolved"] = AxisSpec(bid, "resolved", "full_benchmark", True, lo=lo, hi=hi,
                                           description=f"Percent of {bname} issues resolved")
        for i, r in enumerate(b.get("results", [])):
            name = str(r.get("name") or "").strip()
            if not name:
                errors.append(f"{bname}[{i}] no name")
                continue
            agent = str(r.get("agent") or "").strip()
            if agent and agent.lower() not in name.lower():
                # mini-SWE-agent entries are named after the model only; the result is the system's
                name = f"{agent} + {name}"
            models =[t.split(":", 1)[1].strip() for t in r.get("tags") or [] if t.startswith("Model:")]
            base = models[0] if len(models) == 1 else (None if (r.get("model_display") in (None, "Multiple")) or len(models) > 1
                                                       else r.get("model_display"))
            raw = {k: v for k, v in r.items() if k != "per_instance_details"}
            raw["per_instance_details"] = "(omitted here; in the snapshot file)"
            dates.append(r.get("date") or "")
            rows.append(Row(raw_ref=f"leaderboards[{bname}].results[{i}] {r.get('folder', '')}", raw=raw,
                            name=name, org=r.get("agent_org"), run_date=r.get("date"), is_system=True,
                            base_model=base, scores={f"{bid}/resolved": num(r.get("resolved"))}))
    return ParseResult(rows, axes, cols, errors, data_date=max(dates) if dates else None)
