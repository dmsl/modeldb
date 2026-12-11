"""Stanford CRFM HELM leaderboards (one registry entry per HELM project: capabilities, lite, medhelm).

How it is fetched (file): the public bucket gs://crfm-helm-public, read over HTTPS. The fetcher lists
the project's releases, takes the newest version, and downloads three JSON files of that release:
summary.json (release date), schema.json (model names) and the accuracy table the registry names
(groups/json/<table>.json). Apache-2.0 (HELM project; the bucket has no licence notice of its own).

HELM shows display names ("Claude 3.5 Sonnet (20241022)"); schema.json maps them to HELM's own ids
("anthropic/claude-3-5-sonnet-20241022"). Those are not Hugging Face ids: the part after the slash is
used as the name and the creator as the org.

Each column of the table is "<benchmark> - <metric>". The first numeric column ("Mean score" or
"Mean win rate") is HELM's aggregate over the other columns: kept as a derived axis, never linked.
"""
from __future__ import annotations

import json
import re

from ..parsing import AxisSpec, ParseResult, Row, num, slug

BUCKET = "https://storage.googleapis.com/crfm-helm-public"
LIST = "https://storage.googleapis.com/storage/v1/b/crfm-helm-public/o"


def _version_key(v: str):
    return [int(x) for x in re.findall(r"\d+", v)]


def fetch(src, client, cache):
    from ..fetch import FetchResult, _req_record
    from ..http import FetchError
    c = src["fetch"]["custom"]
    project, table = c["project"], c["table"]
    prefix = f"{project}/benchmark_output/releases/"
    r = client.get(f"{LIST}?prefix={prefix}&delimiter=/")
    versions = [p[len(prefix):].strip("/") for p in json.loads(r.body).get("prefixes", [])]
    versions = [v for v in versions if re.fullmatch(r"v\d+(\.\d+)*", v)]
    if not versions:
        raise FetchError(f"no releases under {prefix}")
    latest = max(versions, key=_version_key)
    out = FetchResult(files={}, requests=[_req_record(r) | {"note": f"{len(versions)} releases; newest {latest}"}],
                      revision=f"{project} {latest}")
    for name, path in (("summary", "summary.json"), ("schema", "schema.json"), ("table", f"groups/json/{table}.json")):
        rr = client.get(f"{BUCKET}/{prefix}{latest}/{path}")
        out.requests.append(_req_record(rr) | {"path": path})
        out.files[name + ".json"] = rr.body
    out.upstream_date = json.loads(out.files["summary.json"]).get("date")
    out.url = f"{BUCKET}/{prefix}{latest}/groups/json/{table}.json"
    out.note = f"release {latest} of HELM {project}; table {table}"
    return out


def metric_range(metric: str) -> tuple[float, float]:
    m = metric.lower()
    if "jury score" in m:
        return 1.0, 5.0     # MedHELM LLM-jury scores, 1-5
    return 0.0, 1.0         # HELM reports accuracy, EM, F1, BLEU as fractions


def parse(files: dict, src: dict, ctx: dict) -> ParseResult:
    project = src["fetch"]["custom"]["project"]
    tag = src["fetch"]["custom"].get("tag", project)
    t = json.loads(files["table.json"])
    schema = json.loads(files["schema.json"])
    summary = json.loads(files["summary.json"])
    release = summary.get("release")
    by_display = {}
    for m in schema.get("models", []):
        for k in ("display_name", "short_display_name"):
            if m.get(k):
                by_display.setdefault(m[k], m)
    header = t.get("header", [])
    cols = {h.get("value") for h in header}
    axes, errors, keys = {}, [], []
    for i, h in enumerate(header):
        if i == 0:
            keys.append(None)
            continue
        value, md = h.get("value", ""), h.get("metadata") or {}
        if not md.get("run_group"):  # HELM's aggregate column
            bid = f"helm_{tag}_mean"
            k = f"{bid}/{slug(value)}"
            axes[k] = AxisSpec(bid, slug(value), "derived", False, lo=0.0, hi=1.0, release=release,
                               description=f"HELM {project}: {value} (aggregate of the other columns)")
        else:
            bid = f"helm_{tag}_{slug(md['run_group'])}"
            lo, hi = metric_range(md.get("metric", ""))
            k = f"{bid}/{slug(md.get('metric', value))}"
            axes[k] = AxisSpec(bid, slug(md.get("metric", value)), "full_benchmark", True, lo=lo, hi=hi,
                               release=release, description=f"HELM {project}: {value}")
        keys.append(k)
    rows = []
    for j, row in enumerate(t.get("rows", [])):
        disp = str(row[0].get("value") or "").strip() if row else ""
        if not disp:
            errors.append(f"row {j}: no model")
            continue
        m = by_display.get(disp)
        if m is None:
            errors.append(f"row {j}: {disp!r} not in schema.json")
        helm_id = (m or {}).get("name") or disp
        name = helm_id.split("/", 1)[1] if "/" in helm_id else helm_id
        scores = {k: num(c.get("value")) for k, c in zip(keys, row) if k}
        raw = {"display_name": disp, "helm_id": helm_id, "release_date": (m or {}).get("release_date"),
               "cells": {header[i].get("value"): c.get("value") for i, c in enumerate(row)}}
        rows.append(Row(raw_ref=f"{release} table row {j}", raw=raw, name=name,
                        org=(m or {}).get("creator_organization"), run_date=summary.get("date"), scores=scores))
    return ParseResult(rows, axes, cols | {"summary:release", "schema:models"}, errors, data_date=summary.get("date"))
