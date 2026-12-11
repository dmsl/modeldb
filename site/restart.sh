#!/usr/bin/env bash
# Restart the demo so it picks up a new automated release (current.sqlite is opened at start).
cd "$(dirname "$0")"
bash stop.sh
sleep 1
bash start.sh
