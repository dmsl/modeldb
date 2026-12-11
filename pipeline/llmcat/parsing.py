"""Shared parsing types and helpers. Each source has its own module in llmcat/sources/.

Parsers: raw snapshot files -> rows of scores.

Each parser returns a ParseResult. A row is one raw record of the source (one CSV line,
one JSON object), keeps a `raw_ref` that locates it in the snapshot and a copy of the
raw record, so every score traces back to its raw row. Parsers do not apply the
catalogue rules (those are in rules.py); they only read what the source says.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
from dataclasses import dataclass, field

import yaml


@dataclass
class AxisSpec:
    benchmark_id: str
    metric: str
    axis_class: str = "full_benchmark"  # full_benchmark | sub_slice | alternate_scoring | subset | derived
    primary: bool = False               # the one axis per (source, benchmark) that ranking uses
    higher_is_better: bool | None = True
    lo: float | None = None
    hi: float | None = None
    release: str | None = None          # data version; part of the axis id when set
    description: str = ""


@dataclass
class Row:
    raw_ref: str
    raw: dict
    name: str
    scores: dict[str, float | None]
    org: str | None = None
    hub_id: str | None = None
    run_date: str | None = None
    variant: str | None = None          # explicit deployment variant given by the source (precision)
    protocol: str | None = None         # evaluation protocol (BFCL FC/Prompt, Aider edit format); not a variant
    is_system: bool | None = None       # True when the source says this is a system
    base_model: str | None = None       # for systems: the model inside, when known
    params_b: float | None = None


@dataclass
class ParseResult:
    rows: list[Row]
    axes: dict[str, AxisSpec]
    columns: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)
    data_date: str | None = None
    notes: list[str] = field(default_factory=list)  # expected skips (e.g. rows that name no model): info, not errors

    @property
    def row_count(self) -> int:
        return len(self.rows)


def num(v) -> float | None:
    """'77.47%' -> 77.47; 'N/A', '', '-', None, NaN -> None (missing, never zero)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if (isinstance(v, float) and math.isnan(v)) else float(v)
    s = str(v).strip().replace(",", "")
    if s.endswith("%"):
        s = s[:-1]
    if s in ("", "-", "N/A", "NA", "n/a", "None", "null", "nan"):
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return None if math.isnan(f) else f


def hub_id_from_link(link: str | None) -> str | None:
    if not link:
        return None
    m = re.match(r"https?://huggingface\.co/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)/?$", link.strip())
    if m and not m.group(1).startswith(("spaces/", "datasets/", "docs/", "blog/")):
        return m.group(1)
    return None


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def _one(files: dict, suffix: str) -> bytes:
    hits = [v for k, v in files.items() if k.endswith(suffix)]
    if len(hits) != 1:
        raise ValueError(f"expected one *{suffix} file, found {len(hits)}")
    return hits[0]


def _get(files: dict, prefix: str) -> bytes:
    for k, v in files.items():
        if k.startswith(prefix):
            return v
    raise ValueError(f"file {prefix}* missing from snapshot")
