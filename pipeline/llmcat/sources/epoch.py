"""Epoch AI Benchmarking Hub.

How it is fetched (file): one zip, https://epoch.ai/data/benchmark_data.zip, with one CSV per benchmark
and benchmark_metadata.csv naming each file's score column and scale. CC-BY-4.0 (README in the zip).

Two kinds of file:
  * Epoch's own runs (<benchmark>.csv): Epoch ran the model itself; each row links to its logs.
    Score = mean_score. We never use "Best score (across scorers)" (never the best).
  * <benchmark>_external.csv: results Epoch collected from benchmark authors, under the authors'
    own protocols. Score = the column benchmark_metadata.csv names.
Files that copy a leaderboard we already pull directly are skipped (registry: skip_files), so the
same results are not counted twice.

Model names carry a reasoning-effort suffix after an underscore ("gpt-5-mini-2025-08-07_high");
it becomes the variant, never part of the model name. Rows without a "Model version" use the
"Name" column (models from papers that Epoch has not mapped). Rows with an "Agent" column are agent
systems (Terminal-Bench, OSWorld): kept, never ranked. Rows naming no model are skipped and counted.
Files the metadata does not list can be added in the registry (extra_files: {file: score column}).
"""
from __future__ import annotations

import csv
import io
import re
import zipfile

from ..parsing import AxisSpec, ParseResult, Row, num, slug

EFFORT = re.compile(r"_(minimal|low|medium|high|xhigh|max|none|unknown|default|thinking|non-thinking|\d+k)$", re.I)


def bench_id(source_file: str) -> str:
    stem = source_file.rsplit("/", 1)[-1].removesuffix(".csv").removesuffix("_external")
    return "epoch_" + slug(stem)


def split_model(v: str) -> tuple[str, str | None]:
    v = v.strip()
    m = EFFORT.search(v)
    if m:
        return v[:m.start()], m.group(1).lower()
    return v, None


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    z = zipfile.ZipFile(io.BytesIO(next(v for k, v in files.items() if k.endswith(".zip"))))
    names = set(z.namelist())

    def table(name):
        return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))

    meta = table("benchmark_metadata.csv")
    for f, col in (src.get("extra_files") or {}).items():
        meta.append({"benchmark": f.removesuffix(".csv"), "source_file": f, "score_column": col, "scale": "1.0"})
    skip = set(src.get("skip_files") or [])
    lo, hi = src["expect"]["score_range"]
    axes, rows, cols, errors, dates, notes = {}, [], set(), [], [], []
    cols |= {"benchmark_metadata.csv:" + c for c in (meta[0] if meta else {})}
    for b in meta:
        f = (b.get("source_file") or "").strip()
        if not f or f in skip:
            continue
        if f not in names:
            errors.append(f"{f}: listed (metadata or extra_files) but not in the zip")
            continue
        recs = table(f)
        if not recs:
            continue
        own = "mean_score" in recs[0]
        col = "mean_score" if own else (b.get("score_column") or "").strip()
        if col not in recs[0]:
            errors.append(f"{f}: score column {col!r} not in the file")
            continue
        scale = num(b.get("scale")) or 1.0
        bid = bench_id(f)
        superseded = bool((b.get("superseded_by") or "").strip())
        key = f"{bid}/{col}"
        axes[key] = AxisSpec(
            bid, slug(col), "full_benchmark" if not superseded else "alternate_scoring", primary=not superseded,
            lo=lo, hi=hi,
            description=(f"{b.get('benchmark')}: " + ("Epoch's own run (mean over scorers)" if own else
                         f"collected by Epoch from the benchmark authors ({col})") + ", as percent"
                         + (f"; superseded by {b['superseded_by']}" if superseded else "")))
        unnamed = 0
        for i, r in enumerate(recs, start=2):
            mv = (r.get("Model version") or "").strip()
            agent = (r.get("Agent") or "").strip()
            if agent.lower() in ("true", "yes"):      # some files use the column as a flag, not a name
                agent = "agent"
            elif agent.lower() in ("false", "no"):
                agent = ""
            if not mv and not (r.get("Name") or "").strip() and not agent:
                unnamed += 1
                continue
            v = num(r.get(col))
            if mv:
                name, effort = split_model(mv)
            else:
                name, effort = (r.get("Name") or "").strip(), None
            is_system = bool(agent)
            if is_system:
                base = name or None
                name, effort = (f"{agent} + {name}" if name else agent), None
            run = (r.get("Started at") or r.get("Date of evaluation") or "")[:10] or None
            if own and run:
                dates.append(run)
            raw = {k: r.get(k) for k in r if k not in ("Training compute notes",)}
            rows.append(Row(raw_ref=f"{f} line {i}", raw=raw, name=name, org=(r.get("Organization") or None),
                            variant=effort, run_date=run, is_system=is_system or None,
                            base_model=base if is_system else None,
                            scores={key: None if v is None else round(v * scale * 100, 6)}))
        if unnamed:
            notes.append(f"{f}: {unnamed} rows name no model or agent; skipped")
    return ParseResult(rows, axes, cols, errors, data_date=max(dates) if dates else ctx.get("upstream_date"), notes=notes)
