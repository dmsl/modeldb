# ModelDB-Edge

ModelDB-Edge finds a quantized LLM file for a Raspberry Pi 5 (8 GB) that fits limits you set on file size, peak memory, generation speed, prompt speed, and MMLU accuracy. It ranks 128 published variants in the browser and includes measurements of five files on our own Pi. A small local FastAPI app serves the page and reads numeric limits from a sentence; no API key or network model is needed.

## Quick start

Needs Python 3 (tested with 3.13) and an internet connection for the page fonts and icons (the page still works without them, but looks plainer).

Windows (PowerShell):

```powershell
git clone https://github.com/dmsl/modeldb
cd modeldb/edge
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app:app --port 8000
```

macOS / Linux:

```sh
git clone https://github.com/dmsl/modeldb
cd modeldb/edge
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app:app --port 8000
```

Then open http://127.0.0.1:8000/. Stop the server with Ctrl+C. If port 8000 is busy, change `--port` and the URL.

## What to try

The page opens with the request box filled in. Click **Find a model** to get an answer. Each example below can be typed into the box instead.

| Request | Expected result |
| --- | --- |
| `4 GB for the model and ten tokens per second` | 27 of 128 published variants qualify. First: allenai/OLMoE-1B-7B-0924, Q4_0_4_4 (38.0% MMLU, 3.926 GB, 12.989 tok/s published). |
| `2 GB for the model and at least 12 tokens per second` | 22 of 128 qualify. First: meta-llama/Llama-3.2-1B, Q4_0_4_4 (33.4% MMLU). |
| `4 GB for the model and ten tokens per second, using the speeds you measured on your Pi` | Only our 5 re-measured files are considered; 3 qualify. First: OLMoE, Q4_0_4_4, with our measured 15.435 tok/s. |

Open "Source rows for this variant" under an answer to see the evidence behind it. The "All variants" page lists every row, and "Also show variants outside the limits" gives the reason each one is excluded. Ranking is by published MMLU, ties broken by variant ID.

## Data

- 128 published variants: Raspberry Pi 5 (8 GB) rows with file size, generation and prompt speed (llama.cpp) and MMLU of the quantized weights, retrieved 2026-10-11 from the [Nyun AI Edge LLM Leaderboard, pinned revision](https://huggingface.co/spaces/nyunai/edge-llm-leaderboard/tree/bbd04e3942f7b267e031a47862df4a2822556dab), as ingested in ModelDB.
- 5 measured files from our own Pi 5, measured 2026-12-04 with `llama-bench -t 4 -p 512 -n 128` (llama.cpp c2a16c0, one discarded warm-up run plus five kept runs per file). Selecting "Our Pi 5" uses the measured file size and speeds and keeps the published MMLU. Three of the files also have a measured peak memory value. The full setup is stored in the measured JSON file.
- The page loads the data files named in `assets/pi/current.json` and checks their SHA-256 digests in the browser before use.
- `export_pi_evidence.py` shows how the published snapshot was built from ModelDB: the SQL queries (Python's built-in `sqlite3`), the join on (model, variant), the duplicate check, and the hashing. The ModelDB database itself is not in this repository; run against the frozen copy used for the paper, the script reproduces `snapshot-cdb7bb07bce7...json` exactly.

## Layout

- `app.py`: FastAPI app. Serves the page and `POST /pi/parse`.
- `reader.py`: rule-based reader that turns a sentence into numeric limits.
- `export_pi_evidence.py`: builds the published snapshot from the ModelDB SQLite database (not needed to run the page).
- `llm_parser.py`: optional language-model reader. Point it at any OpenAI-compatible chat completions endpoint (hosted, or a local llama.cpp server, Ollama or vLLM) with `LLM_API_URL` and `LLM_MODEL` (plus `LLM_API_KEY` if the endpoint needs one) in the environment or `edge/.env`. Without them, or if a call fails, `reader.py`'s rules are used.
- `assets/pi/`: the page (`index.html`, `pi.js`, `pi.css`) and the data files.
- `assets/site.css`, `assets/demo.css`, `assets/hero.svg`, `assets/dmsl-logo.png`: shared styling and images.

## Sources

1. This repository.
2. ModelDB, the public model catalogue at https://chatucy.cs.ucy.ac.cy/modeldb/. The 128 published rows are the Raspberry Pi 5 slice of the Nyun AI Edge LLM Leaderboard as ingested in ModelDB.
