"""LMArena leaderboards from the Hugging Face dataset lmarena-ai/leaderboard-dataset.

How it is fetched (file): Parquet files ("latest" split) from the Hugging Face dataset, pinned to the
dataset's commit. CC-BY-4.0. Replaces the stale GitHub copy (lmarena/arena-catalog, Dec 2025).

The data is human preference: people vote between two answers. It is a rating, not a graded answer
key (v3 review finding 5), so proposed skill links are partial at most.

One file per board (text, text_style_control, text_factuality, webdev). Each file is long format:
one record per model and category. Categories that match a skill get their own benchmark (part of the
board), so they can be labelled separately; the other categories stay sub-slices of the board.
"""
from __future__ import annotations

import io
from collections import defaultdict

from ..parsing import AxisSpec, ParseResult, Row, num

# category -> benchmark id suffix, for categories that may be linked to a skill on their own
SKILL_CATEGORIES = {
    "coding": "coding",
    "math": "math",
    "instruction_following": "instruction_following",
    "hard_prompts": "hard_prompts",
    "expert": "expert",
    "creative_writing": "creative_writing",
    "multi_turn": "multi_turn",
    "industry_legal_and_government": "legal",
    "industry_medicine_and_healthcare": "medicine",
    "industry_business_and_management_and_financial_operations": "business_finance",
    "industry_life_and_physical_and_social_science": "science",
}
# file -> (board benchmark id, rating label, whether the file's ratings are the primary scoring)
BOARDS = {
    "text_style_control": ("lmarena_text", "elo_style_control", True),
    "text": ("lmarena_text", "elo", False),
    "text_factuality": ("lmarena_text_factuality", "elo", True),
    "webdev": ("lmarena_webdev", "elo", True),
}
REQUIRED = ("model_name", "rating", "category", "leaderboard_publish_date")


def _read(blob: bytes) -> list[dict]:
    import pyarrow.parquet as pq  # only this source needs it
    return pq.read_table(io.BytesIO(blob)).to_pylist()


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    lo, hi = src["expect"]["score_range"]
    axes, rows, cols, errors, dates = {}, [], set(), [], []
    for fname, blob in sorted(files.items()):
        board = fname.rsplit(".", 1)[0]
        if board not in BOARDS:
            errors.append(f"unexpected file {fname}")
            continue
        bench, label, primary_file = BOARDS[board]
        records = _read(blob)
        if records:
            cols |= set(records[0])
        missing = [c for c in REQUIRED if records and c not in records[0]]
        if missing:
            errors.append(f"{fname}: missing columns {', '.join(missing)}")
            continue
        by_model: dict[str, dict] = defaultdict(dict)
        for r in records:
            name = str(r.get("model_name") or "").strip()
            cat = str(r.get("category") or "").strip()
            if not name or not cat:
                errors.append(f"{fname}: record without model or category")
                continue
            by_model[name][cat] = r
            if r.get("leaderboard_publish_date"):
                dates.append(str(r["leaderboard_publish_date"])[:10])
        cats = sorted({c for m in by_model.values() for c in m})
        for cat in cats:
            key = f"{board}/{cat}"
            own = bench == "lmarena_text" and cat in SKILL_CATEGORIES
            b = f"{bench}_{SKILL_CATEGORIES[cat]}" if own else bench
            whole = cat == "overall" or own
            axes[key] = AxisSpec(
                b, f"{label}/{cat}",
                axis_class=("full_benchmark" if primary_file else "alternate_scoring") if whole else "sub_slice",
                primary=whole and primary_file, lo=lo, hi=hi,
                description=f"Arena rating ({label.replace('_', ' ')}), {board} board, category {cat}; "
                            "human preference votes, not a graded answer key")
        for name, by_cat in by_model.items():
            any_rec = next(iter(by_cat.values()))
            scores = {f"{board}/{c}": num(r.get("rating")) for c, r in by_cat.items()}
            raw = {"model_name": name, "organization": any_rec.get("organization"), "license": any_rec.get("license"),
                   "categories": {c: {k: r.get(k) for k in ("rating", "rating_lower", "rating_upper", "vote_count", "rank",
                                                           "leaderboard_publish_date")} for c, r in by_cat.items()}}
            rows.append(Row(raw_ref=f"{fname}:{name}", raw=raw, name=name, org=any_rec.get("organization") or None,
                            run_date=str(any_rec.get("leaderboard_publish_date") or "")[:10] or None, scores=scores))
    return ParseResult(rows, axes, cols, errors, data_date=max(dates) if dates else ctx.get("upstream_date"))
