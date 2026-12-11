#!/usr/bin/env bash
# Stop the catalogue demo.
cd "$(dirname "$0")"
if [ -f datasette.pid ] && kill -0 "$(cat datasette.pid)" 2>/dev/null; then
  kill "$(cat datasette.pid)" && rm -f datasette.pid && echo "stopped"
else
  rm -f datasette.pid; echo "not running"
fi
