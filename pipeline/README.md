# Update pipeline

Pulls public LLM leaderboards on a schedule, checks every pull, and builds a new SQLite release only when every blocking check passes. A source that fails its check keeps its last good pull, unclear model-name matches and new benchmark links wait in a review queue, and when the release gate fails the previous release stays live.

## Run

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python run_pipeline.py
```

| Command | What it does |
| --- | --- |
| `run_pipeline.py` | Pull every source that is due, check, build, release if all blocking checks pass |
| `run_pipeline.py --source bfcl` | Pull only `bfcl` (repeatable); the others keep their last good pull |
| `run_pipeline.py --no-fetch` | Rebuild from stored snapshots, e.g. to apply review decisions |
| `run_pipeline.py --dry-run` | Run everything in a temporary folder |
| `run_pipeline.py --force` | Pull every enabled source even if not due |
| `python -m pytest tests/` | Offline tests (fixtures; the browser test uses a local page) |

Exit code 0 means released or nothing changed; 1 means a blocking check failed and the previous release stays current. Snapshots, releases and state go to `LLMMS_DATA_DIR` (default: this folder).

## Layout

- `sources.yaml`: the source registry: how each leaderboard is fetched, its schedule, its licence, and the checks its data must pass.
- `llmcat/fetch.py`, `http.py`, `gitres.py`, `browser.py`: fetching (files, APIs, pinned GitHub commits, a headless browser).
- `llmcat/sources/`: one parser per source.
- `llmcat/checks.py`, `rules.py`, `identity.py`: per-source checks, cleaning rules, and model-name matching.
- `llmcat/build.py`, `release.py`, `schema.sql`: building the SQLite release and the release gate.
- `seed/`: skills and benchmark-to-skill links. Proposed links are applied only after a person approves them.
- `deploy/`: example cron and systemd units.
