#!/bin/bash
# paper_loop.sh — continuous paper-trading ticker.
# Ticks run_loop.py --paper every 60s. run_loop.py enforces market hours
# (Mon-Fri 06:30-13:00 MST) itself, so this is safe to run 24/7.
# A lock file guarantees a single instance.
exec 9> /tmp/paper_loop.lock
flock -n 9 || { echo "paper_loop already running"; exit 0; }
while true; do
  ~/workspace/venv/bin/python ~/workspace/live-trader/run_loop.py --paper >> ~/workspace/live-trader/loop.log 2>&1
  sleep 60
done
