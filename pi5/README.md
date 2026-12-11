# Raspberry Pi 5 measurements

Our re-measurement of five quantized files from the Edge LLM Leaderboard on a Raspberry Pi 5 (8 GB, Debian 13, active cooling), 4 Dec 2026.

- llama.cpp pinned to `c2a16c0` (the last commit that still supports `Q4_0_4_4`), built with `-mcpu=native`.
- `llama-bench -t 4 -p 512 -n 128`: one discarded warm-up, then five kept runs per file. A run that throttles is retried, and every kept run is logged with its throttle state.
- Phi-3.5-mini and Llama-3.2-1B Q8_0 are the published files. Qwen2.5-1.5B, OLMoE-1B-7B and Llama-3.2-1B `Q4_0_4_4` were re-quantized from the published `Q8_0` files, because no `Q4_0_4_4` file of them is still online, so their sizes can differ from the published ones.

## Scripts

- `setup.sh`: builds the pinned llama.cpp.
- `fetch_models.sh`: downloads the files and re-quantizes where needed.
- `bench.py`: runs the benchmark and logs temperature, clock and throttle state per run.
- `peak_rss.py`: peak memory of one generation run.
- `plot_pi.py`: the measured-vs-published figure.
- `export_pi_measured.py`: writes the measured JSON file used by `edge/`.

## Results (`results/`)

- `results.csv`: every run. `pi_summary.csv`: mean and standard deviation per file against the published speeds.
- `peak_rss.txt`, `machine.txt`, `provenance.txt`, `llama_cpp_commit.txt`: memory, hardware, firmware and build.
- `models_sha256.txt`, `sources_sha256.txt`: SHA-256 of the measured files and of the files they were re-quantized from.
- `pi_measured_vs_published.png` / `.pdf`: the figure.
