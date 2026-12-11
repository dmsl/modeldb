"""fetch -> checks -> parse -> rules -> build -> release."""
from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from . import build as bld
from . import release, state
from .config import load_registry
from .http import client_from_registry
from .pull import accept_held, is_due, iso, run_pull


def run(paths, only: list[str] | None = None, dry_run: bool = False, force: bool = False,
        no_fetch: bool = False, client=None, now: datetime | None = None, log=print) -> dict:
    now = now or datetime.now(timezone.utc)
    reg = load_registry(paths.registry)
    ids = {s["id"] for s in reg["sources"]}
    for o in only or []:
        if o not in ids:
            raise SystemExit(f"unknown source {o}; known: {', '.join(sorted(ids))}")
    paths.ensure()
    real_snap = paths.snapshots
    tmpdir = None
    if dry_run:
        # Work on copies: new snapshots and the build go to a temp dir; nothing under automated/ changes.
        tmpdir = Path(tempfile.mkdtemp(prefix="llmcat-dry-"))
        if paths.state_db.exists():
            shutil.copy2(paths.state_db, tmpdir / "state.sqlite")
        work = replace(paths, build=tmpdir / "build", releases=tmpdir / "build" / "releases", state_dir=tmpdir)
        work.build.mkdir(parents=True)
        if paths.current.is_symlink():
            (work.build / "current.sqlite").symlink_to(paths.current.resolve())
        snap_new = tmpdir / "snapshots"
    else:
        work, snap_new = paths, paths.snapshots
        for stale in paths.build.glob(".building_*.sqlite"):  # left by an interrupted run
            stale.unlink()
    scon = state.open_state(work.state_db)
    decisions = state.load_decisions(paths.review_db)
    client = client or client_from_registry(reg)

    # held pulls that a person accepted become good pulls
    for key, d in decisions.items():
        if d["kind"] == "held_pull" and d["decision"] == "accept_pull":
            if accept_held(scon, int(key.rsplit(":", 1)[1]), now):
                log(f"accepted held pull {key}")

    results = []
    if not no_fetch:
        for s in reg["sources"]:
            if only and s["id"] not in only:
                continue
            st = state.source_state(scon, s["id"])
            due, why = is_due(s, st, now)
            if not (due or (force and s.get("enabled", True)) or (only and s.get("enabled", True)
                                                                    and s.get("status_override") != "archived")):
                results.append({"source": s["id"], "outcome": "skipped", "message": why})
                log(f"  {s['id']:<20} skipped: {why}")
                continue
            log(f"  {s['id']:<20} pulling ({s['method']}) ...")
            r = run_pull(s, snap_new, paths.cache, client, scon, now, reg["user_agent"])
            results.append(r)
            log(f"  {s['id']:<20} {r['outcome']}: {r.get('message', '')}"[:400])

    out = work.build / f".building_{now:%Y%m%dT%H%M%S}.sqlite"
    prev = release.current_release(work)
    snap_root = real_snap
    if dry_run:
        # make dry-run snapshot paths resolvable from the real root
        for row in scon.execute("SELECT pull_id, snapshot_dir FROM pulls WHERE snapshot_dir IS NOT NULL"):
            if not (real_snap / row[1]).exists() and (snap_new / row[1]).exists():
                scon.execute("UPDATE pulls SET snapshot_dir = ? WHERE pull_id = ?", (str(snap_new / row[1]), row[0]))
        scon.commit()
    res = bld.build(reg, work, scon, decisions, now, out, previous=prev, snap_root=snap_root)
    for c in res.checks:
        log(f"  check {'PASS' if c['passed'] else 'FAIL'}{'' if c['blocking'] else ' (info)'} {c['check_name']}: {c['message']}"[:300])
    if dry_run:
        pub = {"published": False, "release": None,
               "reason": f"dry run: would {'publish' if res.ok else 'NOT publish'}; build kept at {out}"}
    else:
        pub = release.publish(work, res, now, force=force)
    summary = {"ran_at": iso(now), "dry_run": dry_run, "pulls": results, "counts": res.counts,
               "blocking_failed": res.blocking_failed, "release": pub}
    if not dry_run:
        (paths.build / "last_run.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    scon.close()
    return summary
