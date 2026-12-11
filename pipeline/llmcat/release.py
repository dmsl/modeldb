"""Publish a build as a release, only if every blocking check passed.

build/releases/automated_<date>.sqlite (+ .changelog.md); build/current.sqlite is a
relative symlink to the newest release. If a blocking check fails, nothing is published
and current.sqlite keeps pointing at the previous release.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from .build import CODE_VERSION, BuildResult


def current_release(paths) -> Path | None:
    p = paths.current
    return p.resolve() if p.is_symlink() and p.resolve().exists() else None


def current_fingerprint(paths) -> str | None:
    cur = current_release(paths)
    if not cur:
        return None
    con = sqlite3.connect(f"file:{cur}?mode=ro", uri=True)
    try:
        r = con.execute("SELECT fingerprint FROM releases ORDER BY built_at DESC LIMIT 1").fetchone()
        return r[0] if r else None
    finally:
        con.close()


def _name(paths, now: datetime) -> str:
    base = f"automated_{now:%Y-%m-%d}"
    if not (paths.releases / f"{base}.sqlite").exists():
        return base
    return f"{base}_{now:%H%M%S}"


def changelog(db: sqlite3.Connection, release_id: str, prev: Path | None) -> list[tuple[str, str, str]]:
    items = []
    q = lambda sql: db.execute(sql).fetchall()  # noqa: E731
    if prev:
        db.execute(f"ATTACH DATABASE 'file:{prev}?mode=ro' AS prev")
        added = q("SELECT model_id FROM models WHERE model_id NOT IN (SELECT model_id FROM prev.models) ORDER BY 1")
        removed = q("SELECT model_id FROM prev.models WHERE model_id NOT IN (SELECT model_id FROM models) ORDER BY 1")
        changed = q("""SELECT o.variant_id, o.axis_id, p.value, o.value FROM observations o
                       JOIN prev.observations p USING (variant_id, axis_id) WHERE p.value != o.value""")
        new_obs = q("""SELECT COUNT(*) FROM observations o LEFT JOIN prev.observations p USING (variant_id, axis_id)
                       WHERE p.value IS NULL""")[0][0]
        gone_obs = q("""SELECT COUNT(*) FROM prev.observations p LEFT JOIN observations o USING (variant_id, axis_id)
                        WHERE o.value IS NULL""")[0][0]
        status = q("""SELECT s.source_id, p.status, s.status FROM sources s JOIN prev.sources p USING (source_id)
                      WHERE p.status != s.status""")
        items.append(("summary", "models added", str(len(added))))
        items.append(("summary", "models removed", str(len(removed))))
        items.append(("summary", "scores changed", str(len(changed))))
        items.append(("summary", "scores added", str(new_obs)))
        items.append(("summary", "scores removed", str(gone_obs)))
        items += [("model_added", r[0], "") for r in added[:500]]
        items += [("model_removed", r[0], "") for r in removed[:500]]
        items += [("score_changed", f"{r[0]} {r[1]}", f"{r[2]:g} -> {r[3]:g}") for r in changed[:500]]
        items += [("status_changed", r[0], f"{r[1]} -> {r[2]}") for r in status]
    else:
        n = q("SELECT COUNT(*) FROM models")[0][0]
        items.append(("summary", "first release", f"{n} models and systems"))
    for sid, status, reason in q("SELECT source_id, status, status_reason FROM sources WHERE status IN ('yellow','red') ORDER BY 1"):
        items.append(("source_" + ("broken" if status == "red" else "stale"), sid, reason))
    items.append(("summary", "review queue", str(q("SELECT COUNT(*) FROM review_queue")[0][0])))
    if prev:
        db.commit()
        db.execute("DETACH DATABASE prev")
    return items


def publish(paths, result: BuildResult, now: datetime, force: bool = False) -> dict:
    """Returns {'published': bool, 'release': name or None, 'reason': str}."""
    if not result.ok:
        result.path.unlink(missing_ok=True)
        return {"published": False, "release": None,
                "reason": "blocking checks failed: " + ", ".join(result.blocking_failed) + "; previous release kept"}
    if not force and current_fingerprint(paths) == result.fingerprint:
        result.path.unlink(missing_ok=True)
        return {"published": False, "release": current_release(paths).stem,
                "reason": "nothing changed since the current release (same snapshots, seed and decisions)"}
    prev = current_release(paths)
    name = _name(paths, now)
    db = sqlite3.connect(f"file:{result.path}", uri=True)  # uri=True so the changelog can ATTACH read-only
    c = result.counts
    db.execute("INSERT INTO releases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (name, now.isoformat(timespec="seconds"), result.fingerprint, prev.stem if prev else None, CODE_VERSION,
                c["models"], c["systems"], c["variants"], c["observations"], c["axes"], c["benchmarks"],
                c["sources_with_data"], c["queue"], None))
    items = changelog(db, name, prev)
    db.executemany("INSERT INTO changelog VALUES (?,?,?,?)", [(name, *i) for i in items])
    db.execute("INSERT OR REPLACE INTO headline VALUES ('release', ?)", (name,))
    db.execute("INSERT OR REPLACE INTO headline VALUES ('built_at', ?)", (now.isoformat(timespec="seconds"),))
    db.commit()
    db.execute("VACUUM")
    db.close()
    paths.releases.mkdir(parents=True, exist_ok=True)
    final = paths.releases / f"{name}.sqlite"
    shutil.move(str(result.path), final)
    (paths.releases / f"{name}.changelog.md").write_text(changelog_md(name, prev, items, result), encoding="utf-8")
    tmp = paths.build / ".current.tmp"
    tmp.unlink(missing_ok=True)
    os.symlink(os.path.relpath(final, paths.build), tmp)
    os.replace(tmp, paths.current)  # atomic switch
    return {"published": True, "release": name, "reason": "all blocking checks passed"}


def changelog_md(name, prev, items, result) -> str:
    lines = [f"# Release {name}", "", f"Previous release: {prev.stem if prev else 'none'}", ""]
    lines += [f"- {k}: {v}" for kind, k, v in items if kind == "summary"]
    for kind, title in (("source_broken", "Sources broken (red)"), ("source_stale", "Sources stale (yellow)"),
                        ("status_changed", "Status changes"), ("model_added", "Models added"),
                        ("model_removed", "Models removed"), ("score_changed", "Scores changed")):
        rows = [(k, v) for kd, k, v in items if kd == kind]
        if rows:
            lines += ["", f"## {title}", ""] + [f"- {k}" + (f": {v}" if v else "") for k, v in rows[:200]]
            if len(rows) > 200:
                lines.append(f"- ... and {len(rows) - 200} more (see the changelog table)")
    lines += ["", "## Build checks", ""] + [
        f"- {'PASS' if c['passed'] else 'FAIL'}{'' if c['blocking'] else ' (not blocking)'} {c['check_name']}: {c['message']}"
        for c in result.checks]
    return "\n".join(lines) + "\n"
