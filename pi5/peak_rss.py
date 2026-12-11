#!/usr/bin/env python3
"""Run ON THE PI. Peak resident memory (RSS) of one llama-bench run per model
(same flags as bench.py). Each model runs in its own child process so the
max RSS is per model. Note: llama.cpp maps the weight file with mmap, so the
touched file pages count toward RSS."""
import resource, subprocess, sys, time
from pathlib import Path

WORK = Path.home() / "pi_bench"
for m in sorted((WORK / "models").glob("*.gguf")):
    code = (
        "import resource,subprocess,sys;"
        "subprocess.run(sys.argv[1:],capture_output=True,check=True);"
        "print(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)"
    )
    cmd = [sys.executable, "-c", code, str(WORK / "llama.cpp" / "llama-bench"), "-m", str(m),
           "-t", "4", "-p", "512", "-n", "128", "-r", "1", "-o", "csv"]
    kb = int(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip())
    print(f"{m.name},file_GB={m.stat().st_size/1e9:.3f},peak_rss_GB={kb*1024/1e9:.3f}", flush=True)
    time.sleep(30)
