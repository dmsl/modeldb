"""One pull of one source: fetch -> snapshot -> (unchanged? stop) -> parse -> checks -> state."""
from __future__ import annotations

import json
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import checks as ck
from . import parsers, snapshots, state
from .config import SCHEDULE_SECONDS
from .fetch import FetchResult, SourceDisabled, fetch_source
from .http import FetchError


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def is_due(src: dict, st: dict, now: datetime) -> tuple[bool, str]:
    if not src.get("enabled", True):
        return False, "disabled in the registry"
    if src.get("status_override") == "archived" and st.get("last_good_pull_id"):
        return False, "archived: pulled once, never re-checked"
    if not st.get("last_attempt_at"):
        return True, "never pulled"
    if st.get("last_outcome") == "failed":
        return True, "last pull failed; retrying"
    last = datetime.fromisoformat(st["last_attempt_at"])
    gap = (now - last).total_seconds()
    if gap >= SCHEDULE_SECONDS[src["schedule"]] - 3600:
        return True, f"{src['schedule']} schedule due"
    return False, f"not due ({src['schedule']}, last pull {gap / 3600:.1f} h ago)"


def snapshot_path(snap_root: Path, rel: str) -> Path:
    return snap_root / rel


def load_parsed(src: dict, snap_root: Path, p: dict):
    """Parse the files of a stored pull (follows same_as for unchanged pulls)."""
    d = snapshots.data_dir(snapshot_path(snap_root, p["snapshot_dir"]))
    meta = snapshots.read_meta(d)
    files = {name: (d / name).read_bytes() for name in meta["files"]}
    ctx = {"revision": meta.get("revision"), "upstream_date": meta.get("upstream_date"), "note": meta.get("note")}
    return parsers.parse(src, files, ctx), d


def _save_checks(con, pull_id, source_id, now, items):
    for c in items:
        con.execute("INSERT INTO source_checks (pull_id, source_id, checked_at, check_name, level, kind, message) "
                    "VALUES (?,?,?,?,?,?,?)", (pull_id, source_id, iso(now), c.name, c.level, c.kind, c.message))


def _insert_pull(con, row: dict) -> int:
    cols = list(row)
    cur = con.execute(f"INSERT INTO pulls ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [row[c] for c in cols])
    return cur.lastrowid


def run_pull(src: dict, snap_root: Path, cache: Path, client, con, now: datetime,
             user_agent: str, snap_rel_root: Path | None = None) -> dict:
    """Pull one source and record everything. Returns a summary dict."""
    sid = src["id"]
    st = state.source_state(con, sid)
    started = now
    st["last_attempt_at"] = iso(now)
    stamp = snapshots.utc_stamp(now)
    base = {"source_id": sid, "started_at": iso(started), "method": src["method"]}

    try:
        res: FetchResult = fetch_source(src, client, cache)
    except SourceDisabled as e:
        pid = _insert_pull(con, base | {"outcome": "disabled", "error": str(e), "finished_at": iso(datetime.now(timezone.utc))})
        _save_checks(con, pid, sid, now, [ck.Check("fetch", ck.INFO, f"not pulled: {e}", "fetch")])
        st.update(last_outcome="disabled", last_pull_id=pid, last_error=str(e))
        state.save_source_state(con, st)
        con.commit()
        return {"source": sid, "outcome": "disabled", "message": str(e)}
    except (FetchError, Exception) as e:  # noqa: BLE001 - any fetch problem is a failed pull
        msg = str(e) if isinstance(e, FetchError) else f"{type(e).__name__}: {e}"
        d = snapshots.new_pull_dir(snap_root, sid, stamp)
        snapshots.write_meta(d, {"source_id": sid, "fetched_at": iso(now), "outcome": "failed", "error": msg,
                                 "user_agent": user_agent, "method": src["method"],
                                 "trace": traceback.format_exc(limit=3) if not isinstance(e, FetchError) else None})
        st["consecutive_failures"] = st.get("consecutive_failures", 0) + 1
        pid = _insert_pull(con, base | {"outcome": "failed", "error": msg, "snapshot_dir": _rel(d, snap_root),
                                        "http_status": str(getattr(e, "status", "") or ""),
                                        "attempts": getattr(e, "attempts", None),
                                        "finished_at": iso(datetime.now(timezone.utc))})
        _save_checks(con, pid, sid, now, [ck.Check("fetch", ck.FAIL, msg, "fetch")])
        st.update(last_outcome="failed", last_pull_id=pid, last_error=msg)
        state.save_source_state(con, st)
        con.commit()
        return {"source": sid, "outcome": "failed", "message": msg, "failures": st["consecutive_failures"]}

    # ---- store the raw bodies (a new directory every time)
    d = snapshots.new_pull_dir(snap_root, sid, stamp)
    finfo = snapshots.write_files(d, res.files)
    combined = snapshots.combined_sha({k: v["sha256"] for k, v in finfo.items()})
    total = sum(v["bytes"] for v in finfo.values())
    duration = sum(r.get("duration_s") or 0 for r in res.requests)
    meta = {"source_id": sid, "fetched_at": iso(now), "method": src["method"], "url": res.url,
            "revision": res.revision, "upstream_date": res.upstream_date, "note": res.note,
            "sha256": combined, "bytes": total, "duration_s": round(duration, 3), "files": finfo,
            "requests": res.requests, "user_agent": user_agent}
    statuses = ",".join(str(r.get("status")) for r in res.requests)
    row = base | {"snapshot_dir": _rel(d, snap_root), "sha256": combined, "bytes": total, "url": res.url,
                  "http_status": statuses, "duration_s": round(duration, 3),
                  "attempts": max([r.get("attempts") or 1 for r in res.requests] or [1]),
                  "revision": res.revision, "upstream_date": res.upstream_date,
                  "requests_json": json.dumps(res.requests, default=str)}

    # ---- unchanged? (same bytes as the last good pull, or as a pull already held for review)
    good = state.pull(con, st.get("last_good_pull_id"))
    held = state.pull(con, st.get("last_pull_id")) if st.get("last_outcome") == "held" else None
    same = next((p for p in (good, held) if p and p["sha256"] == combined), None)
    if same:
        snapshots.drop_bodies(d, finfo)
        meta.update(outcome="unchanged" if same is good else "held", same_as=Path(same["snapshot_dir"]).name)
        snapshots.write_meta(d, meta)
        outcome = "unchanged" if same is good else "held"
        pid = _insert_pull(con, row | {"outcome": outcome, "same_as_pull_id": same["pull_id"],
                                       "row_count": same["row_count"], "columns_json": same["columns_json"],
                                       "upstream_date": same["upstream_date"] or res.upstream_date,
                                       "finished_at": iso(datetime.now(timezone.utc))})
        items = [ck.Check("unchanged", ck.PASS, f"sha256 equals pull {same['pull_id']}; not parsed again", "fetch")]
        if outcome == "held":  # still waiting for review: repeat why it was held
            items += [ck.Check(c["check_name"], c["level"], c["message"], c["kind"]) for c in con.execute(
                "SELECT * FROM source_checks WHERE pull_id = ? AND kind != 'freshness' AND check_name != 'unchanged'",
                (same["pull_id"],))]
        # freshness is re-evaluated: the same bytes get older every day
        items += [x for x in ck.pull_checks(src, _Empty(), None, None, same["upstream_date"], now) if x.kind == "freshness"]
        _save_checks(con, pid, sid, now, items)
        st.update(consecutive_failures=0, last_outcome=outcome, last_pull_id=pid, last_error=None)
        if outcome == "unchanged":
            st["last_success_at"] = iso(now)
        state.save_source_state(con, st)
        con.commit()
        return {"source": sid, "outcome": outcome, "message": f"unchanged since pull {same['pull_id']}",
                "rows": same["row_count"], "bytes": total}

    # ---- parse and check
    ctx = {"revision": res.revision, "upstream_date": res.upstream_date, "note": res.note}
    try:
        parsed = parsers.parse(src, res.files, ctx)
    except Exception as e:  # noqa: BLE001
        msg = f"parse failed: {type(e).__name__}: {e}"
        meta.update(outcome="failed", error=msg)
        snapshots.write_meta(d, meta)
        st["consecutive_failures"] = st.get("consecutive_failures", 0) + 1
        pid = _insert_pull(con, row | {"outcome": "failed", "error": msg, "finished_at": iso(datetime.now(timezone.utc))})
        _save_checks(con, pid, sid, now, [ck.Check("parse", ck.FAIL, msg, "schema")])
        st.update(last_outcome="failed", last_pull_id=pid, last_error=msg)
        state.save_source_state(con, st)
        con.commit()
        return {"source": sid, "outcome": "failed", "message": msg, "failures": st["consecutive_failures"]}

    upstream = parsed.data_date or res.upstream_date
    prev = None
    if good:
        prev = {"row_count": good["row_count"], "columns": json.loads(good["columns_json"] or "[]")}
    accepted = set(json.loads(st["accepted_columns_json"])) if st.get("accepted_columns_json") else None
    items = [ck.Check("fetch", ck.PASS, f"{len(res.files)} file(s), {total:,} bytes, HTTP {statuses}", "fetch")]
    items += ck.pull_checks(src, parsed, prev, accepted, upstream, now)
    outcome = ck.pull_outcome(items)
    meta.update(outcome=outcome, row_count=parsed.row_count, upstream_date=upstream)
    snapshots.write_meta(d, meta)
    err = "; ".join(c.message for c in items if c.level == ck.FAIL) or None
    pid = _insert_pull(con, row | {"outcome": outcome, "row_count": parsed.row_count,
                                   "columns_json": json.dumps(sorted(parsed.columns)), "upstream_date": upstream,
                                   "error": err, "finished_at": iso(datetime.now(timezone.utc))})
    _save_checks(con, pid, sid, now, items)
    if outcome == "failed":
        st["consecutive_failures"] = st.get("consecutive_failures", 0) + 1
        st.update(last_outcome="failed", last_pull_id=pid, last_error=err)
    else:
        st.update(consecutive_failures=0, last_outcome=outcome, last_pull_id=pid, last_error=None)
        if outcome == "good":
            st.update(last_good_pull_id=pid, last_success_at=iso(now),
                      accepted_columns_json=json.dumps(sorted(parsed.columns)))
    state.save_source_state(con, st)
    con.commit()
    warns = [c.message for c in items if c.level in (ck.WARN, ck.FAIL)]
    return {"source": sid, "outcome": outcome, "rows": parsed.row_count, "bytes": total,
            "message": "; ".join(warns) if warns else "all checks passed", "failures": st.get("consecutive_failures", 0)}


def accept_held(con, pull_id: int, now: datetime) -> bool:
    """A person accepted a held pull in the review queue: it becomes the good pull."""
    p = state.pull(con, pull_id)
    if not p or p["outcome"] != "held":
        return False
    target = state.pull(con, p["same_as_pull_id"]) if p.get("same_as_pull_id") else p
    st = state.source_state(con, p["source_id"])
    if st.get("last_good_pull_id") and st["last_good_pull_id"] >= target["pull_id"]:
        return False
    con.execute("UPDATE pulls SET outcome = 'good' WHERE pull_id = ?", (target["pull_id"],))
    st.update(last_good_pull_id=target["pull_id"], last_success_at=iso(now), accepted_columns_json=target["columns_json"])
    if st.get("last_outcome") == "held":
        st["last_outcome"] = "good"
    state.save_source_state(con, st)
    _save_checks(con, target["pull_id"], p["source_id"], now,
                 [ck.Check("accepted", ck.PASS, "held pull accepted in the review queue", "data")])
    con.commit()
    return True


class _Empty:
    rows, axes, columns, errors, row_count = [], {}, set(), [], 0


def _rel(d: Path, root: Path) -> str:
    try:
        return str(d.relative_to(root))
    except ValueError:
        return str(d)
