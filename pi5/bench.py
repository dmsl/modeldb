#!/usr/bin/env python3
"""Run ON THE PI after setup.sh. Measures prefill and decode speed for each
GGUF in ~/pi_bench/models, matching Nyun's published setup: llama-bench,
4 threads, 512-token prompt, 128 generated tokens.

Per model: 1 warm-up run (discarded) then REPS kept runs. Each run is a
separate llama-bench call with -r 1 so we can log temperature, clock and
throttle flags around it. A run that throttles is retried (up to 2 times).

Output: ~/pi_bench/results.csv, one row per run, plus a sha256 per file.
Usage: python3 bench.py [--reps 5]
"""
import argparse, csv, hashlib, json, os, subprocess, threading, time
from pathlib import Path

WORK = Path.home() / "pi_bench"
BENCH = WORK / "llama.cpp" / "build" / "bin" / "llama-bench"
MODELS = WORK / "models"
OUT = WORK / "results.csv"


def vc(*args):
    try:
        return subprocess.run(["vcgencmd", *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as e:  # noqa: BLE001
        return f"err:{e}"


def throttle_bits():
    raw = vc("get_throttled")  # e.g. throttled=0x0
    try:
        return int(raw.split("=")[1], 16)
    except Exception:  # noqa: BLE001
        return -1


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def read_int(path):
    try:
        return int(Path(path).read_text().strip())
    except Exception:  # noqa: BLE001
        return -1


class Sampler(threading.Thread):
    """Samples temperature, ARM clock and the *current* throttle bits once per
    second while llama-bench runs. The sticky bits from get_throttled stay set
    until reboot, so they cannot tell us whether a later run was throttled."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop = threading.Event()
        self.max_temp, self.min_mhz, self.cur_bits, self.n = -1.0, 10**9, 0, 0

    def run(self):
        while not self.stop.is_set():
            t = read_int("/sys/class/thermal/thermal_zone0/temp") / 1000
            f = read_int("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq") // 1000
            b = throttle_bits()
            self.max_temp = max(self.max_temp, t)
            if f > 0:
                self.min_mhz = min(self.min_mhz, f)
            if b >= 0:
                self.cur_bits |= b & 0xF
            self.n += 1
            self.stop.wait(1.0)


def cool_down(min_wait, target_c=55.0, max_wait=240):
    time.sleep(min_wait)
    t0 = time.time()
    while read_int("/sys/class/thermal/thermal_zone0/temp") / 1000 > target_c and time.time() - t0 < max_wait:
        time.sleep(5)


def run_once(model):
    cmd = [str(BENCH), "-m", str(model), "-t", "4", "-p", "512", "-n", "128",
           "-r", "1", "-o", "json"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"llama-bench failed on {model.name}:\n{p.stderr[-2000:]}")
    rows = json.loads(p.stdout)
    out = {"commit": rows[0].get("build_commit", "")}
    for r in rows:
        if r.get("n_prompt", 0) > 0 and r.get("n_gen", 0) == 0:
            out["prefill_tps"] = r["avg_ts"]
        elif r.get("n_gen", 0) > 0 and r.get("n_prompt", 0) == 0:
            out["decode_tps"] = r["avg_ts"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--cooldown", type=int, default=20, help="seconds between runs")
    a = ap.parse_args()

    models = sorted(MODELS.glob("*.gguf"))
    if not models:
        raise SystemExit(f"no .gguf files in {MODELS}")
    fields = ["file", "sha256", "size_bytes", "run", "kept", "attempt", "prefill_tps", "decode_tps",
              "temp_before", "temp_after", "max_temp_c", "min_arm_mhz", "throttle_bits_during", "samples",
              "throttled_before", "throttled_after", "throttle_event", "ext5v", "llama_commit", "unix_time"]
    new = not OUT.exists()
    with open(OUT, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        if new:
            w.writeheader()
        for m in models:
            digest = sha256(m)
            print(f"== {m.name} sha256={digest[:12]}", flush=True)
            for run in range(a.reps + 1):  # run 0 = warm-up
                for attempt in range(3):
                    cool_down(a.cooldown)
                    t0, tb = vc("measure_temp"), throttle_bits()
                    s = Sampler()
                    s.start()
                    try:
                        res = run_once(m)
                    finally:
                        s.stop.set()
                        s.join()
                    t1, ta = vc("measure_temp"), throttle_bits()
                    # event: under-voltage / capping / throttling / soft temp limit active at any
                    # sample during the run, or a new sticky bit appeared
                    event = s.cur_bits != 0 or (ta & 0xF) != 0 or (tb >= 0 and (ta & ~tb & 0xF0000) != 0)
                    w.writerow({
                        "file": m.name, "sha256": digest, "size_bytes": os.path.getsize(m),
                        "run": run, "kept": int(run > 0 and not event), "attempt": attempt,
                        "prefill_tps": res.get("prefill_tps"), "decode_tps": res.get("decode_tps"),
                        "temp_before": t0, "temp_after": t1, "max_temp_c": round(s.max_temp, 1),
                        "min_arm_mhz": s.min_mhz, "throttle_bits_during": hex(s.cur_bits), "samples": s.n,
                        "throttled_before": hex(tb), "throttled_after": hex(ta), "throttle_event": int(event),
                        "ext5v": vc("pmic_read_adc", "EXT5V_V"), "llama_commit": res.get("commit"),
                        "unix_time": int(time.time()),
                    })
                    fh.flush()
                    tag = "warm-up" if run == 0 else f"run {run}"
                    print(f"  {tag}: prefill {res.get('prefill_tps'):.2f}  decode {res.get('decode_tps'):.2f} tok/s"
                          f"  max {s.max_temp:.1f}C  min {s.min_mhz} MHz  bits {hex(s.cur_bits)}"
                          f"{'  RETRY' if event else ''}", flush=True)
                    if not event:
                        break
    print(f"done -> {OUT}")


if __name__ == "__main__":
    main()
