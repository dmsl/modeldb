"""Vectara hallucination leaderboard (HHEM).

How it is fetched (scrape): the leaderboard is published only as a Markdown table in the README of the
GitHub repo vectara/hallucination-leaderboard (pinned to the branch head commit). The parser scrapes
that table, between the LEADERBOARD_START marker and the end of the table, and reads the
"Last updated on <date>" line above it. Apache-2.0.

What it measures: each model summarises the same documents; Vectara's HHEM model judges whether the
summary is consistent with the document. Factual Consistency Rate = 100 - Hallucination Rate, so only
the consistency rate is primary (the other is its complement and is kept as derived).

COMMENTS TO BE REVIEWED 
"""
from __future__ import annotations

import re
from datetime import datetime

from ..parsing import AxisSpec, ParseResult, Row, num

COLUMNS = {
    "Factual Consistency Rate": ("factual_consistency_rate", "full_benchmark", True, True),
    "Hallucination Rate": ("hallucination_rate", "derived", False, False),
    "Answer Rate": ("answer_rate", "derived", False, True),
    "Average Summary Length (Words)": ("average_summary_length_words", "derived", False, None),
}


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    text = next(v for k, v in files.items() if k.lower().endswith(".md")).decode("utf-8")
    start = text.find("LEADERBOARD_START")
    if start < 0:
        raise ValueError("LEADERBOARD_START marker not found in the README")
    body = text[start:]
    date = None
    m = re.search(r"Last updated on ([A-Z][a-z]+ \d{1,2}, \d{4})", body)
    if m:
        date = datetime.strptime(m.group(1), "%B %d, %Y").strftime("%Y-%m-%d")
    lines = body.splitlines()
    hi = next((i for i, l in enumerate(lines) if l.startswith("|") and "Hallucination Rate" in l), None)
    if hi is None:
        raise ValueError("leaderboard table header not found")
    header = [c.strip() for c in lines[hi].strip().strip("|").split("|")]
    lo_, hi_ = src["expect"]["score_range"]
    axes = {}
    for c in header[1:]:
        if c in COLUMNS:
            metric, cls, primary, hib = COLUMNS[c]
            rng = (lo_, hi_) if hib is not None else (None, None)
            axes[metric] = AxisSpec("vectara_hhem", metric, cls, primary, higher_is_better=hib, lo=rng[0], hi=rng[1],
                                    description=f"{c} on Vectara's summarisation test, judged by HHEM")
    rows, errors = [], []
    for n, line in enumerate(lines[hi + 2:], start=hi + 2):
        if not line.startswith("|"):
            break  # end of the table
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != len(header):
            errors.append(f"table line {n}: {len(cells)} cells, header has {len(header)}")
            continue
        rec = dict(zip(header, cells))
        full = rec[header[0]]
        org, name = (full.split("/", 1) if "/" in full else (None, full))
        scores = {COLUMNS[c][0]: num(v) for c, v in rec.items() if c in COLUMNS}
        rows.append(Row(raw_ref=f"README table line {n - hi - 1}", raw=rec, name=name.strip(), org=org, run_date=date,
                        scores=scores))
    return ParseResult(rows, axes, set(header), errors, data_date=date)
