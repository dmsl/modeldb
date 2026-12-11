"""Open LLM Leaderboard v2 (datasets-server rows)

How it is fetched (api): Hugging Face datasets-server rows API, paged (archived source).
"""
from __future__ import annotations

import json

from ..parsing import AxisSpec, Row, ParseResult, num


OPEN_LLM_V2 = {"IFEval Raw": "ifeval", "BBH Raw": "bbh", "MATH Lvl 5 Raw": "math_level5",
               "GPQA Raw": "gpqa", "MUSR Raw": "musr", "MMLU-PRO Raw": "mmlu_pro"}
PRECISION = {"bfloat16": "bf16", "float16": "fp16", "float32": "fp32", "8bit": "int8", "4bit": "int4"}


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    lo, hi = src["expect"]["score_range"]
    axes = {c: AxisSpec(b, c, "full_benchmark", True, lo=lo, hi=hi) for c, b in OPEN_LLM_V2.items()}
    rows, cols, errors = [], set(), []
    for name in sorted(files):
        page = json.loads(files[name])
        for item in page.get("rows", []):
            r = item.get("row", {})
            cols |= set(r)
            full = r.get("fullname")
            if not full:
                errors.append(f"{name} row {item.get('row_idx')}: no fullname")
                continue
            prec = str(r.get("Precision") or "").strip()
            rows.append(Row(raw_ref=f"{name} row_idx {item.get('row_idx')}", raw=r, name=full, hub_id=full,
                            variant=PRECISION.get(prec.lower(), prec.lower() or None),
                            params_b=num(r.get("#Params (B)")),
                            run_date=(str(r.get("Submission Date"))[:10] if r.get("Submission Date") else None),
                            scores={c: num(r.get(c)) for c in OPEN_LLM_V2}))
    return ParseResult(rows, axes, cols, errors)
