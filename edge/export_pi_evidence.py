"""Build the published Pi 5 snapshot (assets/pi/snapshot-<sha256>.json) from ModelDB.

This is the materialization step described in the paper (Section IV). Within one
measurement context (Raspberry Pi 5 8 GB, llama.cpp, the Edge LLM Leaderboard's
quantized-MMLU axis), it restricts three ModelDB tables and joins them on
k = (model_id, variant_id):

    V_c = T_size  JOIN_k  T_decode  JOIN_k  T_prefill  JOIN_k  T_MMLU

- T_decode, T_prefill: inference_measurements joined to model_variants
- T_size:              model_specifications (weight_file_size, GB)
- T_MMLU:              score_observations joined to measurement_axes,
                       skipping rows marked as duplicates

Every value keeps the ID of the source row it came from (the "ids" field: the
witness). If two remaining rows supply the same field for one variant, the
export aborts instead of letting one silently overwrite the other. The snapshot
file is named by its own SHA-256 and records the SHA-256 of the database it was
read from; the page checks the digest before use.

The ModelDB SQLite database is not part of this repository. Run against the
frozen copy used for the paper (database SHA-256 8a07bc68...), this script
reproduces snapshot cdb7bb07bce7... with 128 variants.

Usage: python export_pi_evidence.py --database path/to/msbench.sqlite
"""
import argparse
import hashlib
import json
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile


HERE = Path(__file__).resolve().parent
DEVICE = "raspberry_pi_5_8gb"
SOURCE = "edge_llm"
AXIS = "edge_llm:mmlu_quantised"


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_snapshot(db, database_digest):
    db.row_factory = sqlite3.Row
    device = db.execute(
        "SELECT hardware_id, device, note FROM hardware_profiles WHERE hardware_id = ?", (DEVICE,)
    ).fetchone()
    source = db.execute(
        """SELECT source_id, publisher, url, revision, retrieved_at, unit_note, protocol_note
           FROM source_provenance WHERE source_id = ?""", (SOURCE,)
    ).fetchone()
    rows = {}
    measurements = db.execute(
        """SELECT i.variant_id, v.model_id, v.weight_precision, i.metric, i.value, i.measurement_id
           FROM inference_measurements AS i
           JOIN model_variants AS v ON v.variant_id = i.variant_id AND v.model_id = i.model_id
           WHERE i.hardware_id = ? AND i.measured_by = ? AND i.backend = 'llama_cpp'
             AND i.unit = 'tokens/s' AND i.value_type = 'reported'
             AND i.metric IN ('decode_tokens_per_s', 'prefill_tokens_per_s')
           ORDER BY i.variant_id, i.metric""", (DEVICE, SOURCE)
    )
    for measurement in measurements:
        variant = measurement["variant_id"]
        row = rows.setdefault(variant, {
            "variant": variant, "model": measurement["model_id"], "quant": measurement["weight_precision"],
            "decode": None, "prefill": None, "size": None, "score": None, "ids": {},
        })
        field = {"decode_tokens_per_s": "decode", "prefill_tokens_per_s": "prefill"}[measurement["metric"]]
        add_value(row, field, measurement["value"], measurement["measurement_id"])
    sizes = db.execute(
        """SELECT variant_id, model_id, value_num, spec_id FROM model_specifications
           WHERE attribute = 'weight_file_size' AND reported_by = ? AND unit = 'GB'
             AND value_type = 'reported'""", (SOURCE,)
    )
    for size in sizes:
        row = rows.get(size["variant_id"])
        if row and row["model"] == size["model_id"]:
            add_value(row, "size", size["value_num"], size["spec_id"])
    scores = db.execute(
        """SELECT o.variant_id, o.model_id, o.raw_score, o.observation_id, o.source_model_name, o.raw_file
           FROM score_observations AS o JOIN measurement_axes AS a USING (axis_id)
           WHERE o.axis_id = ? AND a.source_id = ? AND a.higher_is_better = 1
             AND o.duplicate_of_origin_row IS NULL""", (AXIS, SOURCE)
    )
    for score in scores:
        row = rows.get(score["variant_id"])
        if row and row["model"] == score["model_id"]:
            add_value(row, "score", score["raw_score"], score["observation_id"])
            row["source_model"] = score["source_model_name"]
            row["source_file"] = score["raw_file"]
    if not device or not source or not rows:
        raise ValueError("This database does not contain the expected Pi source and measurements.")
    return {
        "format": 1, "database_sha256": database_digest, "hardware": dict(device),
        "source": dict(source), "axis": AXIS, "backend": "llama.cpp", "variants": list(rows.values()),
    }


def add_value(row, field, value, row_id):
    if field in row["ids"]:
        raise ValueError(f"Multiple {field} observations for {row['variant']}. Check comparability before release.")
    row[field] = value
    row["ids"][field] = row_id


def write_atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="frozen ModelDB SQLite file")
    parser.add_argument("--output", type=Path, default=HERE / "assets/pi")
    args = parser.parse_args()
    database = args.database.resolve(strict=True)
    if Path(str(database) + "-wal").exists():
        raise ValueError("Export from a frozen, checkpointed copy of the database.")
    before = database.stat()
    db_digest = sha256_file(database)
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        snapshot = build_snapshot(db, db_digest)
    finally:
        db.close()
    after = database.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("The source changed during export.")
    data = (json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
    digest = hashlib.sha256(data).hexdigest()
    args.output.mkdir(parents=True, exist_ok=True)
    filename = args.output / f"snapshot-{digest}.json"
    if not filename.exists() or filename.read_bytes() != data:
        write_atomic(filename, data)
    # Keep the other keys of current.json (e.g. the measured export) and point it at this snapshot.
    pointer = args.output / "current.json"
    current = json.loads(pointer.read_text()) if pointer.exists() else {}
    current["snapshot"] = digest
    write_atomic(pointer, (json.dumps(current) + "\n").encode())
    print(f"{len(snapshot['variants'])} variants; snapshot SHA-256 {digest}; database SHA-256 {db_digest}")


if __name__ == "__main__":
    main()
