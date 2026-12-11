#!/usr/bin/env bash
# Run the automated catalogue pipeline; if it published a new release, restart the demo site
# so it serves the new current.sqlite. Meant for the systemd timer or the cron line.
# Never put API keys in this file: a keyed source reads its key from the environment.
set -uo pipefail
HOME_DIR=${LLMMS_AUTOMATED_HOME:-/opt/modeldb/pipeline}
export LLMMS_DATA_DIR=${LLMMS_DATA_DIR:-/opt/modeldb/data}
SITE_DIR=${LLMMS_SITE_DIR:-/opt/modeldb/site}
export PYTHONDONTWRITEBYTECODE=1
# Chromium for the browser source lives next to the data, not in ~/.cache
export PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-/opt/modeldb/pw-browsers}
mkdir -p "$LLMMS_DATA_DIR/logs"
LOG="$LLMMS_DATA_DIR/logs/run_$(date -u +%Y%m%dT%H%M%SZ).log"
LAST_RUN="$LLMMS_DATA_DIR/build/last_run.json"
# last_run.json is not rewritten on a crash or a dry run, so only trust it if this run wrote it
STAMP=$(mktemp)
trap 'rm -f "$STAMP"' EXIT
cd "$HOME_DIR"
"$HOME_DIR/venv/bin/python" run_pipeline.py "$@" > "$LOG" 2>&1
rc=$?
if [ "$LAST_RUN" -nt "$STAMP" ] && grep -q '"published": true' "$LAST_RUN"; then
  bash "$SITE_DIR/stop.sh" >> "$LOG" 2>&1
  sleep 1
  bash "$SITE_DIR/start.sh" >> "$LOG" 2>&1
fi
# keep 60 days of logs
find "$LLMMS_DATA_DIR/logs" -name 'run_*.log' -mtime +60 -delete
exit $rc
