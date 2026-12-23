#!/bin/bash
# paper_loop.sh — continuous paper-trading ticker.
# Ticks run_loop.py --paper every 60s. run_loop.py enforces market hours
# (Mon-Fri 09:30-16:00 ET) itself, so this is safe to run 24/7.
# A lock file guarantees a single instance. The lock lives next to this
# script, NOT in /tmp (/tmp is wiped without warning on this VM, which
# would let a second instance start after a wipe).
# Supervised by systemd: paper-loop.service (Restart=always). The 07:00
# supervisor cron remains the backstop and self-heals the service install.
# NOTE: all paths are absolute. This script runs under systemd where HOME
# is /root, so ~ must NOT be used here.
LT=/home/hatch/workspace/live-trader
LOCK_FILE="$LT/.paper_loop.lock"
exec 9> "$LOCK_FILE"
flock -n 9 || { echo "paper_loop already running"; exit 0; }
while true; do
  /home/hatch/workspace/venv/bin/python "$LT/run_loop.py" --paper >> "$LT/loop.log" 2>&1
  sleep 60
done
