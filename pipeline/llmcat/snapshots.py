"""Raw snapshots: automated/snapshots/<source>/<UTC timestamp>/.

Each pull directory holds the raw file(s) exactly as received and meta.json with
URL, HTTP status, size, duration and sha256 per file. Nothing is ever overwritten:
a new pull always gets a new directory. When a pull is byte-identical to the last
good one, only meta.json is kept and it points to the earlier directory (same_as).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def combined_sha(files: dict[str, str]) -> str:
    """One hash for a multi-file pull: sha256 over 'name sha' lines, sorted by name."""
    if len(files) == 1:
        return next(iter(files.values()))
    lines = "".join(f"{k} {files[k]}\n" for k in sorted(files))
    return sha256(lines.encode())


def utc_stamp(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y%m%dT%H%M%S.%fZ")


def new_pull_dir(snapshots: Path, source_id: str, stamp: str) -> Path:
    d = snapshots / source_id / stamp
    d.mkdir(parents=True, exist_ok=False)  # never overwrite
    return d


def write_files(d: Path, files: dict[str, bytes]) -> dict[str, dict]:
    out = {}
    for name, body in files.items():
        safe = name.replace("/", "_")
        (d / safe).write_bytes(body)
        out[safe] = {"sha256": sha256(body), "bytes": len(body)}
    return out


def write_meta(d: Path, meta: dict) -> None:
    (d / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True, default=str), encoding="utf-8")


def read_meta(d: Path) -> dict:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def drop_bodies(d: Path, names) -> None:
    """For an unchanged pull: delete the duplicate bodies, keep meta.json."""
    for n in names:
        p = d / n
        if p.exists():
            p.unlink()


def data_dir(d: Path) -> Path:
    """The directory that holds this pull's bodies (follows same_as for unchanged pulls)."""
    meta = read_meta(d)
    if meta.get("same_as"):
        return d.parent / meta["same_as"]
    return d


def verify(d: Path) -> list[str]:
    """Re-hash the files of a pull; return a list of problems (empty = intact)."""
    problems = []
    meta = read_meta(d)
    src = data_dir(d)
    for name, info in meta.get("files", {}).items():
        p = src / name
        if not p.exists():
            problems.append(f"{p} missing")
        elif sha256(p.read_bytes()) != info["sha256"]:
            problems.append(f"{p} sha256 mismatch")
    return problems


def remove_tree(d: Path) -> None:
    shutil.rmtree(d, ignore_errors=True)
