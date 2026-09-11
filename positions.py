#!/usr/bin/env python3
"""Position state for the live-trader. JSON file, one record per position.

A position record:
  symbol, qty, entry_order_id, entry_price, entry_time,
  stop_order_id, stop_price, target_order_id, target_price,
  status: open | closed, close_reason, close_price, close_time
"""
import json
import time
from pathlib import Path

STATE = Path(__file__).parent / "positions.json"


def load():
    if not STATE.exists():
        return {"positions": []}
    return json.loads(STATE.read_text())


def save(state):
    STATE.write_text(json.dumps(state, indent=2))


def add_position(rec):
    st = load()
    st["positions"] = [p for p in st["positions"] if p["symbol"] != rec["symbol"]]
    st["positions"].append(rec)
    save(st)


def update_position(symbol, **kw):
    st = load()
    for p in st["positions"]:
        if p["symbol"] == symbol:
            p.update(kw)
    save(st)


def get_position(symbol):
    st = load()
    for p in st["positions"]:
        if p["symbol"] == symbol and p["status"] == "open":
            return p
    return None


def open_positions():
    return [p for p in load()["positions"] if p["status"] == "open"]


def close_position(symbol, reason, price=None):
    update_position(symbol, status="closed", close_reason=reason,
                    close_price=price, close_time=time.strftime("%Y-%m-%dT%H:%M:%S"))


def traded_today(symbol):
    """True if we already opened a position in symbol today (no same-day re-entry)."""
    import datetime
    today = datetime.date.today().isoformat()
    st = load()
    return st.get("traded_dates", {}).get(symbol) == today


def mark_traded(symbol):
    import datetime
    st = load()
    st.setdefault("traded_dates", {})[symbol] = datetime.date.today().isoformat()
    save(st)
