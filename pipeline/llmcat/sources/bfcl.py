"""BFCL (data_overall.csv)

How it is fetched (file): CSV from the GitHub repo HuanzhiMao/BFCL-Result, newest dated folder.
"""
from __future__ import annotations

import csv
import io
import re

from ..parsing import AxisSpec, Row, ParseResult, num, hub_id_from_link, _one


BFCL_LOWER = ("Total Cost", "Latency", "Format Sensitivity")


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    text = _one(files, ".csv").decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    cols = set(reader.fieldnames or [])
    release = None
    m = re.search(r"(\d{4}-\d{2}-\d{2})/score/", ctx.get("note") or "")
    if m:
        release = m.group(1)
    lo, hi = src["expect"]["score_range"]
    axes = {}
    skip = {"Rank", "Model", "Model Link", "Organization", "License"}
    for c in reader.fieldnames or []:
        if c in skip:
            continue
        if c.startswith(BFCL_LOWER):
            axes[c] = AxisSpec("bfcl", c, "derived", False, higher_is_better=False, release=release)
        else:
            axes[c] = AxisSpec("bfcl", c, "full_benchmark" if c == "Overall Acc" else "sub_slice",
                               primary=c == "Overall Acc", lo=lo, hi=hi, release=release)
    rows, errors = [], []
    for i, r in enumerate(reader, start=2):  # line numbers as in the file (header = line 1)
        name = (r.get("Model") or "").strip()
        if not name:
            errors.append(f"line {i}: no model name")
            continue
        protocol = None
        m = re.search(r"\s*\((FC|Prompt)\)\s*$", name, re.I)
        if m:  # BFCL runs each model in native function-calling (FC) or prompt mode
            protocol, name = m.group(1).lower(), name[:m.start()].strip()
        rows.append(Row(raw_ref=f"line {i}", raw=r, name=name, org=r.get("Organization") or None, protocol=protocol,
                        hub_id=hub_id_from_link(r.get("Model Link")),
                        scores={c: num(r.get(c)) for c in axes}, run_date=release))
    return ParseResult(rows, axes, cols, errors, data_date=release)
