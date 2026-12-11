"""The data-quality rules from the v3 review, enforced in every build.

  one_run_per_axis     one score per model variant per axis: a 0 next to a real score is missing,
                       then the latest run wins; wide spreads (> 20% of the axis range) are flagged
  is_failed_run        a row whose scores are all 0 is a failed run: missing, never zero
  duplicate_axes       axes of one source with identical scores for every entry are dropped
  capability_links     one coverage label per benchmark per capability; conflicts fail the build;
                       subsets next to their whole and totals of their own parts are not used
  percentiles /        percentile per axis among ranked models (systems excluded); skill score =
  capability_scores    mean; evidence-adjusted 50 + (mean-50)*n/(n+2); only entries with >= 2 axes
                       from >= 2 sources get a rank
  score_jumps          changes over 20% of the axis range since the previous release -> review
  blocking_checks      what must hold for a release
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from . import snapshots

SPREAD_LIMIT = 0.20
JUMP_LIMIT = 0.20
K_SHRINK = 2
MIN_AXES, MIN_SOURCES = 2, 2


def is_failed_run(row, axes) -> bool:
    """Every score of the row is 0 (cost and latency columns, which have no declared range, are ignored)."""
    vals = [v for k, v in row.scores.items() if v is not None and k in axes and axes[k].lo is not None]
    return len(vals) >= 2 and all(v == 0 for v in vals)


def axis_ranges(runs: dict, axes: dict) -> dict:
    """Observed range of each axis (max - min over all runs); the declared range if that is 0."""
    lo, hi = {}, {}
    for (vid, aid), lst in runs.items():
        for r in lst:
            lo[aid] = min(lo.get(aid, r["value"]), r["value"])
            hi[aid] = max(hi.get(aid, r["value"]), r["value"])
    out = {}
    for aid in axes:
        rng = (hi[aid] - lo[aid]) if aid in hi else 0
        if not rng and axes[aid].get("score_lo") is not None and axes[aid].get("score_hi") is not None:
            rng = axes[aid]["score_hi"] - axes[aid]["score_lo"]
        out[aid] = rng or None
    return out


def one_run_per_axis(runs: dict, ranges: dict):
    obs, other, spreads, missing = [], [], [], []
    for (vid, aid), lst in runs.items():
        real = [r for r in lst if r["value"] != 0]
        zeros = [r for r in lst if r["value"] == 0]
        if real and zeros:
            for z in zeros:
                missing.append(_ref(z) | {"raw_value": 0.0, "reason": "zero_next_to_real"})
            lst = real
        # latest run first; on the same date the source's preferred protocol, then the later row
        lst = sorted(lst, key=lambda r: (r["run_date"] or "", r["order"]))
        chosen = lst[-1]
        for r in lst[:-1]:
            if (r["run_date"] or "") < (chosen["run_date"] or ""):
                why = "older_run"
            elif r.get("protocol") != chosen.get("protocol"):
                why = f"other_protocol ({r.get('protocol')}; kept {chosen.get('protocol')})"
            else:
                why = "earlier_in_source"
            other.append(_ref(r) | {"value": r["value"], "run_date": r["run_date"], "protocol": r.get("protocol"), "reason": why})
        wide = 0
        if len(lst) > 1 and ranges.get(aid):
            lowest, highest = min(r["value"] for r in lst), max(r["value"] for r in lst)
            share = (highest - lowest) / ranges[aid]
            if share > SPREAD_LIMIT:
                wide = 1
                spreads.append({"variant_id": vid, "axis_id": aid, "lowest": lowest, "highest": highest,
                                "axis_range": ranges[aid], "spread_share": round(share, 4), "runs": len(lst)})
        obs.append(_ref(chosen) | {"value": chosen["value"], "run_date": chosen["run_date"], "protocol": chosen.get("protocol"),
                                   "runs": len(lst), "wide_spread": wide})
    return obs, other, spreads, missing


def _ref(r):
    return {"variant_id": r["variant_id"], "axis_id": r["axis_id"], "pull_id": r["pull_id"], "raw_ref": r["raw_ref"]}


def duplicate_axes(obs: list, axes: dict, min_shared: int = 3) -> dict:
    by_axis = defaultdict(dict)
    for o in obs:
        by_axis[o["axis_id"]][o["variant_id"]] = o["value"]
    sig = defaultdict(list)
    for aid, m in by_axis.items():
        if len(m) >= min_shared:
            sig[(axes[aid]["source_id"], tuple(sorted(m.items())))].append(aid)
    dropped = {}
    for (src, items), group in sig.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda a: (-axes[a]["is_primary"], a))  # keep the primary axis, else the first by name
        for a in group[1:]:
            dropped[a] = {"axis_id": a, "source_id": src, "duplicate_of": group[0], "shared_entries": len(items),
                          "reason": "every score identical to another axis of the same source"}
    return dropped


def capability_links(benchmarks: dict, v3_links: dict, decisions: dict, cap_ids: set):
    cand = defaultdict(list)
    for bid, b in benchmarks.items():
        for l in v3_links.get(b.get("v3_benchmark") or "", []) or []:
            cand[(bid, l["capability_id"])].append({"coverage": l["coverage"], "origin": f"v3:{b['v3_benchmark']}",
                                                    "what_is_tested": l.get("what_is_tested"), "limitations": l.get("limitations"),
                                                    "reference": l.get("reference_id")})
    for key, d in decisions.items():
        if d["kind"] != "benchmark_label" or d["decision"] != "link":
            continue
        bid = key.split(":", 1)[1]
        if bid not in benchmarks:
            continue
        for p in d.get("payload") or []:
            cand[(bid, p["capability_id"])].append({"coverage": p["coverage"], "origin": "review",
                                                    "what_is_tested": p.get("reason"), "limitations": None,
                                                    "reference": f"review decision {d['decided_at']}"})
    links, conflicts = [], []
    for (bid, cap), lst in sorted(cand.items()):
        labels = sorted({x["coverage"] for x in lst})
        if cap not in cap_ids:
            conflicts.append({"benchmark_id": bid, "capability_id": cap, "labels": "unknown capability",
                              "origins": ",".join(x["origin"] for x in lst)})
            continue
        if len(labels) > 1:
            conflicts.append({"benchmark_id": bid, "capability_id": cap, "labels": ",".join(labels),
                              "origins": ",".join(f"{x['origin']}={x['coverage']}" for x in lst)})
            continue
        x = lst[0]
        links.append({"benchmark_id": bid, "capability_id": cap, "coverage": labels[0],
                      "origin": ",".join(sorted({y["origin"] for y in lst})), "what_is_tested": x["what_is_tested"],
                      "limitations": x["limitations"], "reference": x["reference"], "used": 0, "not_used_reason": None})
    linked = {(l["benchmark_id"], l["capability_id"]) for l in links}
    for l in links:
        b = benchmarks[l["benchmark_id"]]
        if l["coverage"] != "direct":
            l["not_used_reason"] = f"coverage is {l['coverage']}; rankings use direct links only"
        elif b["total_of_parts"]:
            l["not_used_reason"] = "total of its own parts (would count the parts twice)"
        elif b.get("part_of") and (b["part_of"], l["capability_id"]) in linked:
            l["not_used_reason"] = f"subset of {b['part_of']}, which is linked to the same skill"
        else:
            l["used"] = 1
    return links, conflicts


def percentiles(obs: list, axes: dict, ranked: set, use_axes: set) -> list:
    by_axis = defaultdict(list)
    for o in obs:
        if o["axis_id"] in use_axes and o["variant_id"] in ranked:
            by_axis[o["axis_id"]].append((o["variant_id"], o["value"]))
    out = []
    for aid, lst in by_axis.items():
        hib = axes[aid]["higher_is_better"] != 0
        vals = sorted(v for _, v in lst)
        n = len(vals)
        for vid, v in lst:
            if n == 1:
                p = 50.0
            else:
                below = sum(1 for x in vals if x < v) if hib else sum(1 for x in vals if x > v)
                p = 100.0 * below / (n - 1)
            out.append({"variant_id": vid, "axis_id": aid, "value": v, "percentile": round(p, 2), "entries_on_axis": n})
    return out


def capability_scores(pct: list, axes: dict, used_bench_caps: dict, variants: dict, family: dict | None = None) -> list:
    """Mean percentile per variant and skill. The same test published by several sources (one family,
    e.g. GPQA from Epoch, HELM and the Open LLM Leaderboard) is averaged first and counts as one test,
    so a model is not rewarded twice for one test, and one test cannot pass the 2-test rule on its own."""
    family = family or {}
    groups = defaultdict(lambda: defaultdict(list))
    for p in pct:
        a = axes[p["axis_id"]]
        for cap in used_bench_caps.get(a["benchmark_id"], []):
            fam = family.get(a["benchmark_id"], a["benchmark_id"])
            groups[(p["variant_id"], cap)][fam].append((p["percentile"], a["source_id"]))
    rows = []
    for (vid, cap), fams in groups.items():
        lst = [(sum(x for x, _ in v) / len(v), {s for _, s in v}) for v in fams.values()]
        n = len(lst)
        srcs = sorted(set().union(*(s for _, s in lst)))
        mean = sum(x for x, _ in lst) / n
        rows.append({"variant_id": vid, "model_id": variants[vid]["model_id"], "capability_id": cap, "axes": n,
                     "sources": len(srcs), "source_list": ",".join(srcs), "mean_percentile": round(mean, 2),
                     "evidence_adjusted": round(50 + (mean - 50) * n / (n + K_SHRINK), 2),
                     "top_eligible": int(n >= MIN_AXES and len(srcs) >= MIN_SOURCES), "rank": None})
    by_cap = defaultdict(list)
    for r in rows:
        if r["top_eligible"]:
            by_cap[r["capability_id"]].append(r)
    for lst in by_cap.values():
        lst.sort(key=lambda r: (-r["evidence_adjusted"], -r["mean_percentile"], r["variant_id"]))
        for i, r in enumerate(lst, 1):
            r["rank"] = i
    return rows


def score_jumps(obs: list, previous: Path | None, ranges: dict, decisions: dict) -> list:
    from .build import _item
    if not previous or not Path(previous).exists():
        return []
    con = sqlite3.connect(f"file:{previous}?mode=ro", uri=True)
    try:
        prev = {(v, a): x for v, a, x in con.execute("SELECT variant_id, axis_id, value FROM observations")}
        carried = con.execute("SELECT * FROM review_queue WHERE kind = 'score_jump'").fetchall()
        cols = [d[0] for d in con.execute("SELECT * FROM review_queue LIMIT 0").description]
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out = []
    # an open jump stays open until someone decides it, even though the new value is now the baseline
    current = {f"score_jump:{o['variant_id']}|{o['axis_id']}|{o['value']:g}" for o in obs}
    for row in carried:
        item = dict(zip(cols, row))
        if item["item_key"] in current and item["item_key"] not in decisions:
            item.pop("first_seen", None)
            out.append(item)
    seen = {i["item_key"] for i in out}
    for o in obs:
        old = prev.get((o["variant_id"], o["axis_id"]))
        rng = ranges.get(o["axis_id"])
        if old is None or not rng or abs(o["value"] - old) <= JUMP_LIMIT * rng:
            continue
        key = f"score_jump:{o['variant_id']}|{o['axis_id']}|{o['value']:g}"
        if key in decisions or key in seen:
            continue
        out.append(_item("score_jump", key, f"Score jump: {o['variant_id']} on {o['axis_id']}",
                         f"{old:g} -> {o['value']:g} (axis range {rng:g}); reject to exclude the new value",
                         {"old": old, "new": o["value"], "axis_range": rng, "pull_id": o["pull_id"], "raw_ref": o["raw_ref"]},
                         None, round(abs(o["value"] - old) / rng, 3)))
    return out


def blocking_checks(db: sqlite3.Connection, snap_root: Path, primary_count, conflicts, links, benchmarks, loaded) -> list[dict]:
    q = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    out = []

    def add(name, passed, msg, blocking=1):
        out.append({"check_name": name, "blocking": blocking, "passed": int(bool(passed)), "message": msg})

    add("coverage_labels_agree", not conflicts,
        "one coverage label per benchmark per skill" if not conflicts else
        "conflicts: " + "; ".join(f"{c['benchmark_id']}/{c['capability_id']} {c['origins']}" for c in conflicts[:5]))
    multi = [f"{s}/{b}" for (s, b), n in primary_count.items() if n > 1]
    add("one_primary_axis_per_benchmark", not multi, "one total weight per benchmark per source" if not multi else "several primary axes: " + ", ".join(multi))
    n = q("""SELECT COUNT(*) FROM capability_links l JOIN benchmarks b USING (benchmark_id)
             JOIN capability_links p ON p.benchmark_id = b.part_of AND p.capability_id = l.capability_id
             WHERE l.used = 1 AND p.used = 1""") + q("SELECT COUNT(*) FROM capability_links l JOIN benchmarks b USING (benchmark_id) WHERE l.used = 1 AND b.total_of_parts = 1")
    add("no_subset_next_to_whole", n == 0, f"{n} used links of a subset next to its whole, or of a total")
    n = q("SELECT COUNT(*) FROM (SELECT 1 FROM observations GROUP BY variant_id, axis_id HAVING COUNT(*) > 1)")
    add("one_run_per_variant_per_axis", n == 0, f"{n} variant/axis pairs with more than one score")
    n = q("""SELECT COUNT(*) FROM observations o JOIN missing_scores m
             ON m.variant_id = o.variant_id AND m.axis_id = o.axis_id AND m.reason = 'zero_next_to_real' WHERE o.value = 0""")
    add("zero_never_next_to_real", n == 0, f"{n} zeros kept next to a real score")
    n = q("SELECT COUNT(*) FROM observations WHERE axis_id IN (SELECT axis_id FROM dropped_axes)")
    add("duplicate_axes_dropped", n == 0, f"{n} scores left on duplicate axes")
    n = q("SELECT COUNT(*) FROM capability_scores c JOIN models m USING (model_id) WHERE m.ranked = 0")
    add("systems_not_ranked", n == 0, f"{n} skill scores belong to systems or unreviewed borderline entries")
    n = q("SELECT COUNT(*) FROM capability_scores WHERE rank IS NOT NULL AND top_eligible = 0")
    add("rank_needs_two_axes_two_sources", n == 0, f"{n} ranked entries with fewer than {MIN_AXES} axes from {MIN_SOURCES} sources")
    fk = db.execute("PRAGMA foreign_key_check").fetchall()
    add("foreign_keys", not fk, f"{len(fk)} foreign-key violations" + (f": {fk[:3]}" if fk else ""))
    n = q("SELECT COUNT(*) FROM observations o LEFT JOIN raw_rows r USING (pull_id, raw_ref) WHERE r.raw_json IS NULL")
    problems = []
    for s, p, _ in loaded:
        problems += snapshots.verify(snap_root / p["snapshot_dir"])
    add("every_score_traces_to_snapshot", n == 0 and not problems,
        f"{n} scores without a raw row; {len(problems)} snapshot problems" + (f": {problems[:3]}" if problems else ""))
    live = q("SELECT COUNT(DISTINCT a.source_id) FROM axes a JOIN sources s USING (source_id) WHERE s.status_override IS NULL")
    add("at_least_one_live_source", live > 0, f"{live} live sources with data")
    # not blocking: reported on the site and in the changelog
    bad = db.execute("SELECT source_id || ' ' || status FROM sources WHERE status IN ('yellow','red')").fetchall()
    add("sources_healthy", not bad, "all sources green or grey" if not bad else "not green: " + ", ".join(r[0] for r in bad), blocking=0)
    add("review_queue", True, f"{q('SELECT COUNT(*) FROM review_queue')} open items", blocking=0)
    return out
