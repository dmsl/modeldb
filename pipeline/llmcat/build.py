"""Build one catalogue database from the latest good pull of every source.

Steps: load pulls -> benchmarks/axes -> model identity -> observations under the v3-review
rules -> capability links -> percentiles and skill scores -> review queue -> blocking checks.
The result is a complete SQLite file; release.py decides whether it becomes a release.

NEEDS TO BE CHECK MANUALLY 
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from . import checks as ck
from . import identity as ident
from . import rules, snapshots, state
from .config import SCHEDULE_SECONDS
from .pull import iso, load_parsed

CODE_VERSION = "automated-catalogue 1.0"
SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")

# What approve / reject mean for each kind of review item.
MEANING = {
    "model_match": ("merge", "keep_separate"),
    "system_borderline": ("mark_system", "not_system"),
    "benchmark_label": ("link", "no_link"),
    "score_jump": ("accept", "exclude"),
    "held_pull": ("accept_pull", "keep_previous"),
    "source_red": ("acknowledge", "dismiss"),
}


@dataclass
class BuildResult:
    path: Path
    fingerprint: str
    checks: list[dict]
    counts: dict
    queue: int
    blocking_failed: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocking_failed


def axis_id_for(sid: str, a) -> str:
    return f"{sid}:{a.benchmark_id}:{a.metric}" + (f"@{a.release}" if a.release else "")


def _load_seed(seed: Path) -> tuple[list[dict], dict, dict]:
    caps = yaml.safe_load((seed / "capabilities.yaml").read_text(encoding="utf-8"))["capabilities"]
    v3 = yaml.safe_load((seed / "v3_links.yaml").read_text(encoding="utf-8"))["v3_benchmark_links"]
    prop = yaml.safe_load((seed / "proposed_links.yaml").read_text(encoding="utf-8")).get("proposals", {})
    return caps, v3, prop


def _file_hash(*paths: Path) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.read_bytes())
    return h.hexdigest()


def build(reg: dict, paths, scon: sqlite3.Connection, decisions: dict, now: datetime,
          out: Path, previous: Path | None = None, snap_root: Path | None = None) -> BuildResult:
    snap_root = snap_root or paths.snapshots
    caps, v3_links, proposals = _load_seed(paths.seed)
    cap_ids = {c["capability_id"] for c in caps}
    srcs = {s["id"]: s for s in reg["sources"]}

    # ------------------------------------------------------------ latest good pull per source
    loaded = []  # (src, pull, parsed)
    for s in reg["sources"]:
        st = state.source_state(scon, s["id"])
        p = state.pull(scon, st.get("last_good_pull_id"))
        if p and s.get("enabled", True):
            parsed, _ = load_parsed(s, snap_root, p)
            loaded.append((s, p, parsed))

    # ------------------------------------------------------------ benchmarks and axes
    benchmarks, axes = {}, {}
    primary_count = Counter()
    for s, p, parsed in loaded:
        for bid, b in s.get("benchmarks", {}).items():
            benchmarks[bid] = {"benchmark_id": bid, "name": b["name"], "source_id": s["id"], "v3_benchmark": b.get("v3_benchmark"),
                               "part_of": b.get("part_of"), "total_of_parts": int(bool(b.get("total_of_parts"))), "declared": 1,
                               "family": b.get("family") or b.get("v3_benchmark") or bid,
                               "skip_review": b.get("skip_review")}
        for key, a in parsed.axes.items():
            if a.benchmark_id not in benchmarks:
                benchmarks[a.benchmark_id] = {"benchmark_id": a.benchmark_id, "source_id": s["id"],
                                              "name": (a.description.split(";")[0].split(" (")[0] if a.description else "") or a.benchmark_id,
                                              "v3_benchmark": None, "part_of": None, "total_of_parts": 0, "declared": 0,
                                              "family": a.benchmark_id}
            aid = axis_id_for(s["id"], a)
            axes[aid] = {"axis_id": aid, "source_id": s["id"], "benchmark_id": a.benchmark_id, "metric": a.metric,
                         "axis_class": a.axis_class, "is_primary": int(a.primary),
                         "higher_is_better": None if a.higher_is_better is None else int(a.higher_is_better),
                         "score_lo": a.lo, "score_hi": a.hi, "release_tag": a.release, "description": a.description, "_key": key}
            if a.primary:
                primary_count[(s["id"], a.benchmark_id)] += 1

    # ------------------------------------------------------------ identity
    res = resolve_identities(loaded, decisions)

    # ------------------------------------------------------------ observations under the rules
    excluded = {k.split(":", 1)[1] for k, d in decisions.items() if d["kind"] == "score_jump" and d["decision"] == "exclude"}
    runs = defaultdict(list)
    raw_rows = {}
    missing = []
    for s, p, parsed in loaded:
        key_to_axis = {k: axis_id_for(s["id"], a) for k, a in parsed.axes.items()}
        for idx, r in enumerate(parsed.rows):
            raw_rows[(p["pull_id"], r.raw_ref)] = json.dumps(r.raw, default=str, ensure_ascii=False)
            ent = res.row_entity[(s["id"], r.raw_ref)]
            failed_run = rules.is_failed_run(r, parsed.axes)
            for k, v in r.scores.items():
                if v is None:
                    continue  # not reported: missing, never zero
                aid = key_to_axis[k]
                a = parsed.axes[k]
                ref = {"variant_id": ent["variant_id"], "axis_id": aid, "pull_id": p["pull_id"], "raw_ref": r.raw_ref}
                if (a.lo is not None and v < a.lo) or (a.hi is not None and v > a.hi):
                    missing.append(ref | {"raw_value": v, "reason": "out_of_declared_range"})
                elif failed_run:  # every score in the row is 0: a failed run, so none of its numbers count
                    missing.append(ref | {"raw_value": v, "reason": "failed_run_all_zero"})
                elif f"{ent['variant_id']}|{aid}|{v:g}" in excluded:
                    missing.append(ref | {"raw_value": v, "reason": "excluded_in_review"})
                else:
                    pref = s.get("protocol_preference") or []
                    prank = pref.index(r.protocol) if r.protocol in pref else len(pref)
                    runs[(ent["variant_id"], aid)].append({"value": v, "run_date": r.run_date, "protocol": r.protocol,
                                                           "order": (-prank, p["pull_id"], idx), **ref})

    axis_ranges = rules.axis_ranges(runs, axes)
    obs, other_runs, spreads, zero_missing = rules.one_run_per_axis(runs, axis_ranges)
    missing += zero_missing

    dropped = rules.duplicate_axes(obs, axes)
    obs = [o for o in obs if o["axis_id"] not in dropped]

    # ------------------------------------------------------------ capability links
    links, conflicts = rules.capability_links(benchmarks, v3_links, decisions, cap_ids)
    queue = []
    for bid, b in sorted(benchmarks.items()):
        if b["total_of_parts"]:
            continue  # a total of its own parts is never linked, so it needs no label
        if b.get("skip_review"):
            continue  # declared in sources.yaml as not evidence for any skill (reason given there); stays unlinked
        key = f"benchmark_label:{bid}"
        has_v3 = bool(b["v3_benchmark"] and v3_links.get(b["v3_benchmark"]))
        if not has_v3 and key not in decisions:
            prop = proposals.get(bid)
            queue.append(_item("benchmark_label", key,
                               f"New benchmark {bid} has no capability link",
                               f"{b['name']} (source {b['source_id']}). Never auto-labelled. "
                               + ("Proposal: " + ", ".join(f"{x['capability_id']} = {x['coverage']}" for x in prop) if prop
                                  else "No proposal: add one to seed/proposed_links.yaml, or reject to leave it unlinked."),
                               {"benchmark": b, "axes": sorted(a for a, x in axes.items() if x["benchmark_id"] == bid)[:20]},
                               prop or []))

    # ------------------------------------------------------------ percentiles and skill scores
    ranked_variants = {v for v, e in res.variants.items() if res.models[e["model_id"]]["ranked"]}
    used_bench_caps = defaultdict(list)
    for l in links:
        if l["used"]:
            used_bench_caps[l["benchmark_id"]].append(l["capability_id"])
    pct = rules.percentiles(obs, axes, ranked_variants,
                            {a for a, x in axes.items() if x["is_primary"] and x["benchmark_id"] in used_bench_caps and a not in dropped})
    cap_scores = rules.capability_scores(pct, axes, used_bench_caps, res.variants,
                                         {bid: b["family"] for bid, b in benchmarks.items()})

    # ------------------------------------------------------------ more review items
    queue += res.queue
    queue += rules.score_jumps(obs, previous, axis_ranges, decisions)
    for s in reg["sources"]:
        st = state.source_state(scon, s["id"])
        if st.get("last_outcome") == "held":
            p = state.pull(scon, st["last_pull_id"])
            target = p["same_as_pull_id"] or p["pull_id"]
            key = f"held_pull:{s['id']}:{target}"
            if key not in decisions:
                why = [dict(c) for c in scon.execute("SELECT check_name, level, message FROM source_checks WHERE pull_id = ? AND level IN ('warn','fail')", (target,))]
                queue.append(_item("held_pull", key, f"New pull of {s['id']} held: checks warned",
                                   "; ".join(w["message"] for w in why), {"pull_id": target, "checks": why}, None))
        status, reason = ck.source_status(s, st, state.last_checks(scon, s["id"]), now)
        if status == "red":
            key = f"source_red:{s['id']}:{st.get('last_pull_id')}"
            if key not in decisions:
                queue.append(_item("source_red", key, f"Source {s['id']} is red", reason,
                                   {"last_error": st.get("last_error"), "failures": st.get("consecutive_failures")}, None))

    # ------------------------------------------------------------ write
    if out.exists():
        out.unlink()
    db = sqlite3.connect(out)
    db.executescript(SCHEMA)
    _write(db, reg, srcs, scon, now, caps, benchmarks, axes, dropped, raw_rows, res, obs, other_runs, missing,
           spreads, links, conflicts, pct, cap_scores, queue, decisions)

    checks = rules.blocking_checks(db, snap_root, primary_count, conflicts, links, benchmarks, loaded)
    for c in checks:
        db.execute("INSERT INTO build_checks VALUES (?,?,?,?)", (c["check_name"], c["blocking"], c["passed"], c["message"]))
    counts = dict(db.execute("""SELECT 'models', COUNT(*) FROM models WHERE kind='model' UNION ALL
        SELECT 'systems', COUNT(*) FROM models WHERE kind='system' UNION ALL SELECT 'variants', COUNT(*) FROM model_variants UNION ALL
        SELECT 'observations', COUNT(*) FROM observations UNION ALL SELECT 'axes', COUNT(*) FROM axes UNION ALL
        SELECT 'benchmarks', COUNT(*) FROM benchmarks UNION ALL SELECT 'queue', COUNT(*) FROM review_queue UNION ALL
        SELECT 'sources_with_data', COUNT(DISTINCT source_id) FROM axes UNION ALL
        SELECT 'scored_entries', COUNT(DISTINCT variant_id) FROM capability_scores UNION ALL
        SELECT 'ranked_entries', COUNT(DISTINCT variant_id) FROM capability_scores WHERE rank IS NOT NULL UNION ALL
        SELECT 'missing_scores', COUNT(*) FROM missing_scores UNION ALL SELECT 'other_runs', COUNT(*) FROM other_runs""").fetchall())
    for k, v in counts.items():
        db.execute("INSERT INTO headline VALUES (?,?)", (k, v))
    fp = _fingerprint(loaded, paths, decisions, reg)
    db.commit()
    db.close()
    failed = [c["check_name"] for c in checks if c["blocking"] and not c["passed"]]
    return BuildResult(out, fp, checks, counts, counts["queue"], failed)


def _fingerprint(loaded, paths, decisions, reg) -> str:
    h = hashlib.sha256()
    h.update(CODE_VERSION.encode())
    h.update(_file_hash(*sorted(Path(__file__).parent.rglob("*.py")), Path(__file__).parent / "schema.sql").encode())
    for s, p, _ in sorted(loaded, key=lambda x: x[0]["id"]):
        h.update(f"{s['id']}:{p['sha256']}\n".encode())
    h.update(_file_hash(paths.seed / "capabilities.yaml", paths.seed / "v3_links.yaml", paths.seed / "proposed_links.yaml", paths.registry).encode())
    h.update(json.dumps(sorted((k, d["decision"], json.dumps(d.get("payload"), sort_keys=True)) for k, d in decisions.items())).encode())
    return h.hexdigest()


def _item(kind, key, title, detail, evidence, proposal, score=None):
    a, r = MEANING[kind]
    return {"item_key": key, "kind": kind, "title": title, "detail": detail,
            "evidence_json": json.dumps(evidence, default=str, ensure_ascii=False),
            "proposal_json": json.dumps(proposal, ensure_ascii=False) if proposal is not None else None,
            "approve_means": a, "reject_means": r, "score": score}


# ====================================================================== identity

@dataclass
class Identity:
    models: dict          # model_id -> row dict
    variants: dict        # variant_id -> {model_id, variant}
    aliases: list         # rows for model_aliases
    row_entity: dict      # (source_id, raw_ref) -> {model_id, variant_id}
    queue: list


def resolve_identities(loaded, decisions) -> Identity:
    def dec(key):
        d = decisions.get(key)
        return d["decision"] if d else None

    uf = ident.UnionFind()
    rows_by_key = defaultdict(list)   # lowercased initial id -> list of (src, pull, row, base, variant, how)
    systems = {}
    queue = []
    row_entity = {}
    alias_rows = {}

    for s, p, parsed in loaded:
        for r in parsed.rows:
            reason = None
            if s.get("entries_are_systems") or r.is_system:
                reason = ("system", "every entry of this source is an agent system")
            else:
                hit = ident.system_reason(r.name)
                if hit:
                    kind, why = hit
                    bkey = f"system_borderline:{r.name.lower()}"
                    if kind == "borderline":
                        d = dec(bkey)
                        if d == "not_system":
                            hit = None
                        else:
                            if d != "mark_system":
                                queue.append(_item("system_borderline", bkey, f"Is '{r.name}' a system or a model?",
                                                   f"{why}; source {s['id']}. Excluded from rankings until decided.",
                                                   {"name": r.name, "source": s["id"], "raw_ref": r.raw_ref}, None))
                            reason = ("system" if d == "mark_system" else "borderline", why)
                    else:
                        reason = ("system", why)
            if reason:
                mid = ident.sys_id(s["id"], r.name)
                systems.setdefault(mid, {"model_id": mid, "kind": "system", "display_name": r.name, "org": r.org,
                                         "hub_id": None, "params_b": None, "sources": {s["id"]}, "ranked": 0,
                                         "system_reason": reason[1] + (" (pending review)" if reason[0] == "borderline" else ""),
                                         "base_model": r.base_model})
                row_entity[(s["id"], r.raw_ref)] = {"model_id": mid, "variant_id": mid}
                alias_rows[(s["id"], r.name, mid)] = (mid, mid, "system")
                continue
            base, variant = ident.split_variant(r.name, r.variant)
            init = r.hub_id or ident.ext_id(base)
            rows_by_key[init.lower()].append((s, p, r, base, variant, "hub_id" if r.hub_id else "name"))
            uf.find(init.lower())

    # case-only differences: the lowercased key already merges them. Canonical spelling below.
    hub_keys = {k for k, v in rows_by_key.items() if any(x[2].hub_id for x in v)}
    by_repo = defaultdict(set)
    for k in hub_keys:
        if "/" in k:  # an org-less Hub id such as "gpt2" has no repo part to match
            by_repo[k.split("/", 1)[1]].add(k)
    how_for = {}
    for k in rows_by_key:
        if k.startswith("ext/"):
            name = k[4:]
            hits = by_repo.get(name, set())
            if len(hits) == 1:
                uf.union(k, next(iter(hits)), prefer=lambda a, b: a if not a.startswith("ext/") else b)
                how_for[k] = "ext_equals_hub_repo"

    # decisions already taken on model pairs
    for key, d in decisions.items():
        if d["kind"] == "model_match" and d["decision"] == "merge":
            a, b = key.split(":", 1)[1].split("|")
            if a in rows_by_key and b in rows_by_key:
                uf.union(a, b, prefer=_prefer)
                how_for.setdefault(a, "approved_merge")
                how_for.setdefault(b, "approved_merge")

    groups = defaultdict(list)
    for k in rows_by_key:
        groups[uf.find(k)].append(k)

    models, variants, cands = {}, {}, {}
    for root, keys in groups.items():
        items = [x for k in keys for x in rows_by_key[k]]
        if root.startswith("ext/"):
            mid = root
        else:  # keep the Hugging Face spelling most sources use
            spell = Counter(x[2].hub_id for x in items if x[2].hub_id and x[2].hub_id.lower() == root)
            mid = spell.most_common(1)[0][0] if spell else root
        orgs = {o for x in items if (o := ident.org_of(x[2].hub_id or "", x[2].org))}
        params = next((x[2].params_b for x in items if x[2].params_b), None) or ident.params_b(items[0][3])
        names = Counter(x[3] for x in items)
        is_hub = not mid.startswith("ext/")
        models[mid] = {"model_id": mid, "kind": "model", "display_name": mid if is_hub else names.most_common(1)[0][0],
                       "org": ", ".join(sorted(orgs)) or None, "hub_id": mid if is_hub else None, "params_b": params,
                       "sources": {x[0]["id"] for x in items}, "ranked": 1, "system_reason": None, "base_model": None}
        c = ident.Candidate(mid, set(names), orgs, params, {x[0]["id"] for x in items})
        for s, p, r, base, variant, how in items:
            vid = mid + (f"#{variant}" if variant else "")
            variants[vid] = {"variant_id": vid, "model_id": mid, "variant": variant}
            row_entity[(s["id"], r.raw_ref)] = {"model_id": mid, "variant_id": vid}
            k0 = (r.hub_id or ident.ext_id(base)).lower()
            if k0 != root:
                h = how_for.get(k0) or how_for.get(root) or "approved_merge"
            elif (r.hub_id or ident.ext_id(base)) != mid:
                h = "case_only"
            else:
                h = "hub_id" if r.hub_id else "same_name"
            alias_rows[(s["id"], r.name, vid)] = (mid, vid, h)
            for ak, v in r.scores.items():
                if v is not None:
                    c.scores.setdefault(f"{s['id']}:{ak}#{variant}", v)
        cands[mid] = c

    # similarity among the remaining separate models -> review queue
    for a, b, score, ev in ident.candidate_pairs(list(cands.values())):
        key = "model_match:" + "|".join(sorted([a.model_id.lower(), b.model_id.lower()]))
        if dec(key):
            continue  # keep_separate (or merge already applied above)
        queue.append(_item("model_match", key, f"Same model? {a.model_id}  /  {b.model_id}",
                           f"similarity {score:.2f}; sources {', '.join(sorted(a.sources))} / {', '.join(sorted(b.sources))}",
                           ev | {"a": {"id": a.model_id, "names": sorted(a.names), "orgs": sorted(a.orgs), "params_b": a.params},
                                 "b": {"id": b.model_id, "names": sorted(b.names), "orgs": sorted(b.orgs), "params_b": b.params}},
                           None, round(score, 3)))
    for sid_, srow in systems.items():
        models[sid_] = srow
        variants[sid_] = {"variant_id": sid_, "model_id": sid_, "variant": ""}
    aliases = [{"source_id": k[0], "raw_name": k[1], "model_id": v[0], "variant_id": v[1], "how": v[2]} for k, v in alias_rows.items()]
    # de-duplicate queue items (a borderline name seen in several rows)
    seen, q = set(), []
    for it in queue:
        if it["item_key"] not in seen:
            seen.add(it["item_key"])
            q.append(it)
    return Identity(models, variants, aliases, row_entity, q)


def _prefer(a: str, b: str) -> str:
    if a.startswith("ext/") != b.startswith("ext/"):
        return b if a.startswith("ext/") else a
    return min(a, b)


# ====================================================================== writing

def _ins(db, table, rows, cols):
    if rows:
        db.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       [[r.get(c) for c in cols] for r in rows])


def _write(db, reg, srcs, scon, now, caps, benchmarks, axes, dropped, raw_rows, res, obs, other_runs, missing,
           spreads, links, conflicts, pct, cap_scores, queue, decisions):
    # sources with their current status
    rows = []
    for s in reg["sources"]:
        st = state.source_state(scon, s["id"])
        status, reason = ck.source_status(s, st, state.last_checks(scon, s["id"]), now)
        good = state.pull(scon, st.get("last_good_pull_id"))
        rows.append({"source_id": s["id"], "name": s["name"], "publisher": s["publisher"], "url": s["url"], "licence": s["licence"],
                     "method": s["method"], "schedule": s["schedule"], "status_override": s.get("status_override"),
                     "parser": s["parser"], "enabled": int(s.get("enabled", True)), "key_env": ",".join(s["key_env"]) if isinstance(s.get("key_env"), list) else s.get("key_env"),
                     "status": status, "status_reason": reason, "last_attempt_at": st.get("last_attempt_at"),
                     "last_outcome": st.get("last_outcome"), "last_success_at": st.get("last_success_at"),
                     "next_run_at": next_run(s, st), "last_error": st.get("last_error"),
                     "consecutive_failures": st.get("consecutive_failures", 0),
                     "used_pull_id": good["pull_id"] if good and s.get("enabled", True) else None,
                     "used_rows": good["row_count"] if good else None, "used_fetched_at": good["started_at"] if good else None,
                     "used_revision": good["revision"] if good else None, "upstream_date": good["upstream_date"] if good else None,
                     "fetch_target": _target(s), "expect_json": json.dumps(s["expect"]), "how": s.get("how")})
    _ins(db, "sources", rows, list(rows[0]))
    cols = [r[1] for r in scon.execute("PRAGMA table_info(pulls)")]
    db.executemany(f"INSERT INTO pulls ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", scon.execute("SELECT * FROM pulls").fetchall())
    cols = [r[1] for r in scon.execute("PRAGMA table_info(source_checks)")]
    db.executemany(f"INSERT INTO source_checks ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", scon.execute("SELECT * FROM source_checks").fetchall())

    _ins(db, "capabilities", caps, ["capability_id", "kind", "name", "definition", "sort_order"])
    _ins(db, "benchmarks", list(benchmarks.values()), ["benchmark_id", "name", "source_id", "v3_benchmark", "part_of", "total_of_parts", "declared", "family"])
    stats = defaultdict(list)
    for o in obs:
        stats[o["axis_id"]].append(o["value"])
    for a in axes.values():
        v = stats.get(a["axis_id"], [])
        a.update(observed_min=min(v) if v else None, observed_max=max(v) if v else None, entries=len(v))
    _ins(db, "axes", list(axes.values()), ["axis_id", "source_id", "benchmark_id", "metric", "axis_class", "is_primary",
                                          "higher_is_better", "score_lo", "score_hi", "release_tag", "description",
                                          "observed_min", "observed_max", "entries"])
    _ins(db, "dropped_axes", list(dropped.values()), ["axis_id", "source_id", "duplicate_of", "shared_entries", "reason"])
    db.executemany("INSERT INTO raw_rows VALUES (?,?,?)", [(k[0], k[1], v) for k, v in raw_rows.items()])
    mrows = [m | {"sources": ",".join(sorted(m["sources"]))} for m in res.models.values()]
    _ins(db, "models", mrows, ["model_id", "kind", "display_name", "org", "hub_id", "params_b", "sources", "ranked", "system_reason", "base_model"])
    _ins(db, "model_variants", list(res.variants.values()), ["variant_id", "model_id", "variant"])
    _ins(db, "model_aliases", res.aliases, ["source_id", "raw_name", "model_id", "variant_id", "how"])
    for o in obs:
        o["model_id"] = res.variants[o["variant_id"]]["model_id"]
    _ins(db, "observations", obs, ["variant_id", "model_id", "axis_id", "value", "run_date", "protocol", "pull_id", "raw_ref", "runs", "wide_spread"])
    _ins(db, "other_runs", other_runs, ["variant_id", "axis_id", "value", "run_date", "protocol", "pull_id", "raw_ref", "reason"])
    _ins(db, "missing_scores", missing, ["variant_id", "axis_id", "raw_value", "pull_id", "raw_ref", "reason"])
    _ins(db, "run_spreads", spreads, ["variant_id", "axis_id", "lowest", "highest", "axis_range", "spread_share", "runs"])
    _ins(db, "capability_links", links, ["benchmark_id", "capability_id", "coverage", "origin", "what_is_tested", "limitations", "reference", "used", "not_used_reason"])
    _ins(db, "link_conflicts", conflicts, ["benchmark_id", "capability_id", "labels", "origins"])
    for p in pct:
        p["model_id"] = res.variants[p["variant_id"]]["model_id"]
    _ins(db, "axis_percentiles", pct, ["variant_id", "model_id", "axis_id", "value", "percentile", "entries_on_axis"])
    _ins(db, "capability_scores", cap_scores, ["variant_id", "model_id", "capability_id", "axes", "sources", "source_list",
                                               "mean_percentile", "evidence_adjusted", "top_eligible", "rank"])
    first_seen = iso(now)
    for q in queue:
        q["first_seen"] = first_seen
    _ins(db, "review_queue", queue, ["item_key", "kind", "title", "detail", "evidence_json", "proposal_json",
                                     "approve_means", "reject_means", "score", "first_seen"])
    _ins(db, "review_decisions", [d | {"applied_in_build": 1} for d in decisions.values()],
         ["item_key", "kind", "decision", "choice", "payload_json", "note", "decided_at", "decided_via", "applied_in_build"])


def next_run(s: dict, st: dict) -> str | None:
    if not s.get("enabled", True) or st.get("last_outcome") == "disabled":
        return None
    if s.get("status_override") == "archived" and st.get("last_good_pull_id"):
        return None
    if not st.get("last_attempt_at"):
        return "next scheduled run"
    last = datetime.fromisoformat(st["last_attempt_at"])
    step = 86400 if st.get("last_outcome") == "failed" else SCHEDULE_SECONDS[s["schedule"]]
    return iso(last + timedelta(seconds=step))


def _target(s: dict) -> str:
    f = s["fetch"]
    if "github" in f:
        g = f["github"]
        what = g.get("latest") or ", ".join(g.get("files", {}).values())
        return f"github.com/{g['repo']} ({g['branch']}): {what}"
    if "hf_rows" in f:
        return f"datasets-server rows: {f['hf_rows']['dataset']}"
    if "page" in f:
        return f"{f['page']} (background: {', '.join(f['capture'])})"
    if "hf_files" in f:
        h = f["hf_files"]
        return f"huggingface.co/{h.get('type', 'datasets')}/{h['repo']}: {', '.join(h['files'].values())}"
    if "custom" in f:
        c = f["custom"]
        return c.get("target") or ", ".join(f"{k}={v}" for k, v in c.items())
    if "http" in f:
        h = f["http"]
        return h.get("url") or ", ".join((h.get("urls") or {}).values())
    return ""
