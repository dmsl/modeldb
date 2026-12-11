"""Exports our own Raspberry Pi 5 measurements for the Pi finder page.

Reads results.csv (kept runs only), peak_rss.txt and the published snapshot,
and writes web/assets/pi/measured-<sha256>.json. The page verifies that hash in
the browser, the same way it verifies the published snapshot. It then records
the digest in current.json under "measured".

Measured mode uses file size from the run's byte count, measured speeds and peak RSS for
three files. MMLU comes from the published logical variant.

Usage (from llm-ms/demo):
  python pi_bench/export_pi_measured.py
"""
import csv, glob, hashlib, json, statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
PI = HERE.parent / "web" / "assets" / "pi"

# file-name substring -> catalogue variant id (same rule as plot_pi.py)
def variant_of(fname):
    f = fname.lower()
    if "llama-3.2-1b" in f:
        return "meta-llama/Llama-3.2-1B||" + ("Q4_0_4_4" if "q4_0_4_4" in f else "Q8_0")
    for key, var in {"phi-3.5-mini": "microsoft/Phi-3.5-mini-instruct||Q4_0_4_4",
                     "olmoe-1b-7b": "allenai/OLMoE-1B-7B-0924||Q4_0_4_4",
                     "qwen2.5-1.5b": "Qwen/Qwen2.5-1.5B||Q4_0_4_4"}.items():
        if key in f:
            return var
    return None


def main():
    current = json.loads((PI / "current.json").read_text())
    snap = json.loads((PI / f"snapshot-{current['snapshot']}.json").read_text())
    published = {v["variant"]: v for v in snap["variants"]}

    rss = {}
    for line in (HERE / "peak_rss.txt").read_text().splitlines():
        name, _, peak = line.split(",")
        rss[name] = float(peak.split("=")[1])

    runs = {}
    with open(HERE / "results.csv", newline="") as fh:
        for r in csv.DictReader(fh):
            if r["kept"] == "1":
                runs.setdefault(r["file"], []).append(r)

    rows = []
    for fname, rs in sorted(runs.items()):
        var = variant_of(fname)
        assert var in published, fname
        pre = [float(r["prefill_tps"]) for r in rs]
        dec = [float(r["decode_tps"]) for r in rs]
        rows.append({
            "variant": var,
            "file": fname,
            "file_sha256": rs[0]["sha256"],
            "file_gb": round(int(rs[0]["size_bytes"]) / 1e9, 3),
            "converted_from_q8_0": "from-Q8_0" in fname,
            "runs": len(rs),
            "prefill": round(statistics.mean(pre), 3), "prefill_sd": round(statistics.stdev(pre), 3),
            "decode": round(statistics.mean(dec), 3), "decode_sd": round(statistics.stdev(dec), 3),
            "max_temp_c": max(float(r["max_temp_c"]) for r in rs),
            "throttled_runs": sum(r["throttle_bits_during"] != "0x0" for r in rs),
            "peak_rss_gb": rss.get(fname),
        })

    out = {
        "format": 1,
        "published_snapshot": current["snapshot"],
        "setup": {
            "device": "Raspberry Pi 5 Model B, 8 GB",
            "os": "Debian 13 (trixie), kernel 6.18.65, firmware 8f766213",
            "runtime": "llama.cpp c2a16c0 (Dec 2024), Makefile build, -mcpu=native",
            "command": "llama-bench -t 4 -p 512 -n 128 -r 1",
            "protocol": "1 discarded warm-up plus 5 kept runs per file; temperature, clock and throttle flags sampled every second",
            "cooling": "official case fan, lid off",
            "measured_on": "2026-12-04",
        },
        "variants": rows,
    }
    data = json.dumps(out, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(data).hexdigest()
    for old in glob.glob(str(PI / "measured-*.json")):
        Path(old).unlink()
    (PI / f"measured-{digest}.json").write_bytes(data)
    current["measured"] = digest
    (PI / "current.json").write_text(json.dumps(current))
    print(digest, len(rows), "variants")


if __name__ == "__main__":
    main()
