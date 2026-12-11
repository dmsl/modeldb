#!/usr/bin/env bash
# Start the ModelDB site (Datasette). Binds 127.0.0.1 unless HOST is set.
set -euo pipefail
cd "$(dirname "$0")"
PORT=${PORT:-8099}
HOST=${HOST:-127.0.0.1}
if [ "$HOST" != "127.0.0.1" ] && [ ! -f auth_users.json ]; then echo "refusing to bind $HOST without auth_users.json"; exit 1; fi
if [ -f datasette.pid ] && kill -0 "$(cat datasette.pid)" 2>/dev/null; then
  echo "already running (pid $(cat datasette.pid)) on $HOST:$PORT"; exit 0
fi
export PYTHONDONTWRITEBYTECODE=1
# Serve whichever databases exist in data/: the frozen release, its skill tables, and the
# pipeline's current release (point automated_catalog.sqlite at the pipeline's build/current.sqlite).
DBS=()
for db in curated_v3 index_view automated_catalog; do [ -e "data/$db.sqlite" ] && DBS+=(-i "data/$db.sqlite"); done
[ ${#DBS[@]} -gt 0 ] || { echo "no databases in data/"; exit 1; }
DATASETTE=${DATASETTE:-venv/bin/datasette}
nohup "$DATASETTE" serve \
  "${DBS[@]}" \
  --metadata metadata.yml --template-dir templates \
  --plugins-dir plugins \
  --host "$HOST" --port "$PORT" \
  --setting sql_time_limit_ms 3000 --setting facet_time_limit_ms 1500 \
  --setting max_returned_rows 2000 --setting default_page_size 50 \
  --setting allow_download on --setting num_sql_threads 4 \
  > datasette.log 2>&1 &
echo $! > datasette.pid
# warm the home page (first render is slow) so the first real visitor is not the one who waits
(sleep 5; curl -s -m 30 -o /dev/null -H "X-Warm: 1" "http://$HOST:$PORT/") >/dev/null 2>&1 &
echo "started (pid $(cat datasette.pid)) on $HOST:$PORT; log: $(pwd)/datasette.log"
