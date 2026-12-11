"""Parser registry: raw snapshot files -> rows of scores.

Each source has its own module in llmcat/sources/ (see its docstring for how it is fetched).
Shared types and helpers are in llmcat/parsing.py and re-exported here.
"""
from __future__ import annotations

from .parsing import AxisSpec, ParseResult, Row, hub_id_from_link, num, slug  # noqa: F401 (re-exported)
from .sources import PARSERS


def parse(src: dict, files: dict, ctx: dict) -> ParseResult:
    fn = PARSERS.get(src["parser"])
    if fn is None:
        raise ValueError(f"unknown parser {src['parser']}")
    return fn(files, src, ctx)
