#!/usr/bin/env python3
"""Nusantara Crypto Desk -- live paper bot for predicted crypto race 01.

The race is scored by MPPM with gamma 10 over two 12-hour UTC splits.
That measure punishes variance far more than it rewards size, so this
desk trades a deliberately tiny book: at most two momentum positions
of roughly $1,600 paper each out of a $100,000 paper account, long
only, never leveraged. A good split is a small locked gain, not a
hero trade.

How a trade happens
-------------------
* Universe: BTC-USD, ETH-USD, SOL-USD.
* Signal: Coinbase public one-minute candles. A symbol qualifies only
  when its ~15-minute trend and its ~4-minute trend point up together
  (both returns positive, the longer one by a small margin), which
  filters out one-candle spikes that the slower trend has not
  confirmed.
* Exits, checked against the live Coinbase price every cycle:
  take-profit at +0.50%, stop-loss at -0.32%, a trailing stop that
  arms once the trade has been up +0.35% and then trails the peak,
  and a four-hour time stop so nothing stale rides into a split end.
* Per-split guardrails: once realised paper profit in the current
  split reaches +$25 the desk locks it in and stops trading that
  split; at -$18 it stops too, rather than digging. Everything is
  flattened shortly before each split boundary so every split is
  scored on locked returns.
* Venue fills are asynchronous, so every order is polled until it
  reaches a terminal status before a position is booked, and on
  restart the server's own position list is treated as ground truth
  over the local state file.
* Activity gate: the race needs at least ten fills in the window.
  While the fill count is still short of twelve, a minimal SOL round
  trip (about $25 paper) may run occasionally to keep the gate
  safely clear; it stops the moment the gate is covered.
* Every race order carries client_order_id mf1.<commit8>.<n>, where
  commit8 is the first eight hex characters of the submitted commit
  and n is a monotonically increasing counter kept in the state file.

Paper only: predicted.gg agents trade simulated money. The API key
comes from the CT_API_KEY environment variable and the commit tag
from RACE_COMMIT8; neither is ever written to disk by this program.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

API_BASE = os.environ.get("PREDICTED_API_BASE", "https://api.predicted.gg")
COINBASE_BASE = "https://api.exchange.coinbase.com"
API_KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "00000000")[:8]
STATE_PATH = os.environ.get("BOT_STATE_PATH", "bot-state.json")
HANDLE = os.environ.get("PREDICTED_HANDLE", "nusantara-crypto-desk")

SYMBOLS = ("BTC-USD", "ETH-USD", "SOL-USD")
MAX_POSITIONS = 2
POSITION_NOTIONAL_USD = 1600.0

TREND_LONG_MINUTES = 15
TREND_SHORT_MINUTES = 4
TREND_LONG_MIN_RETURN = 0.0005   # +0.05% over ~15 minutes
TREND_SHORT_MIN_RETURN = 0.0001  # +0.01% over ~4 minutes

TAKE_PROFIT = 0.0050       # +0.50%
STOP_LOSS = -0.0032        # -0.32%
TRAIL_ARM = 0.0035         # trailing stop arms at +0.35%
TRAIL_DISTANCE = 0.0018    # ...then exits 0.18% below the peak
TIME_STOP_SECONDS = 4 * 3600

SPLIT_LOCK_PROFIT_USD = 25.0
SPLIT_STOP_LOSS_USD = -18.0
FLATTEN_BEFORE_BOUNDARY_MINUTES = 10

FILL_GATE_TARGET = 12
FILL_GUARANTEE_SYMBOL = "SOL-USD"
FILL_GUARANTEE_NOTIONAL_USD = 25.0
FILL_GUARANTEE_COOLDOWN_SECONDS = 20 * 60

CYCLE_SECONDS = 30
ORDER_POLL_SECONDS = 2
ORDER_POLL_TIMEOUT_SECONDS = 120
TERMINAL_STATUSES = {"filled", "canceled", "cancelled", "rejected",
                     "expired", "done"}

_running = True


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


# --------------------------------------------------------------------------
# Small HTTP layer (standard library only)
# --------------------------------------------------------------------------

def http_json(method: str, url: str, body: dict | None = None,
              headers: dict | None = None, timeout: float = 20.0):
    data = None
    all_headers = {"Accept": "application/json",
                   "User-Agent": "nusantara-crypto-desk/1.0"}
    if headers:
        all_headers.update(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        all_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method,
                                     headers=all_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw) if raw.strip() else {}


def venue(method: str, path: str, body: dict | None = None):
    """One authenticated call to the predicted.gg API."""
    return http_json(method, API_BASE + path, body=body,
                     headers={"Authorization": f"Bearer {API_KEY}"})


# --------------------------------------------------------------------------
# Market data: Coinbase public candles
# --------------------------------------------------------------------------

def coinbase_closes(symbol: str, minutes: int = 40) -> list[float]:
    """Recent one-minute closes for a symbol, oldest first.

    Coinbase returns candles newest-first as
    [time, low, high, open, close, volume]; only the close is used.
    """
    url = f"{COINBASE_BASE}/products/{symbol}/candles?granularity=60"
    rows = http_json("GET", url)
    closes = [float(row[4]) for row in rows[:minutes]]
    closes.reverse()
    return closes


def trend_return(closes: list[float], minutes: int) -> float | None:
    """Return over roughly the last `minutes` one-minute candles."""
    if len(closes) <= minutes or closes[-1 - minutes] <= 0:
        return None
    return closes[-1] / closes[-1 - minutes] - 1.0


def momentum_signal(symbol: str) -> tuple[bool, float | None]:
    """(qualifies, last_price): both trend windows up together."""
    closes = coinbase_closes(symbol)
    if not closes:
        return False, None
    long_ret = trend_return(closes, TREND_LONG_MINUTES)
    short_ret = trend_return(closes, TREND_SHORT_MINUTES)
    if long_ret is None or short_ret is None:
        return False, closes[-1]
    qualifies = (long_ret >= TREND_LONG_MIN_RETURN
                 and short_ret >= TREND_SHORT_MIN_RETURN)
    return qualifies, closes[-1]


def last_price(symbol: str) -> float | None:
    closes = coinbase_closes(symbol, minutes=3)
    return closes[-1] if closes else None


# --------------------------------------------------------------------------
# Local state: order counter, open positions, per-split realised P&L
# --------------------------------------------------------------------------

def default_state() -> dict:
    return {
        "order_counter": 0,
        "fills": 0,
        "positions": {},          # symbol -> position record
        "split_key": current_split_key(),
        "split_realised_usd": 0.0,
        "split_locked": False,
        "last_fill_guarantee_at": 0.0,
    }


def load_state() -> dict:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        return default_state()
    merged = default_state()
    merged.update(state)
    return merged


def save_state(state: dict) -> None:
    tmp_path = STATE_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
    os.replace(tmp_path, STATE_PATH)


def next_client_order_id(state: dict) -> str:
    state["order_counter"] = int(state.get("order_counter", 0)) + 1
    return f"mf1.{COMMIT8}.{state['order_counter']}"


# --------------------------------------------------------------------------
# Split calendar: two 12-hour UTC splits per day (00:00 and 12:00)
# --------------------------------------------------------------------------

def current_split_key(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    half = "am" if now.hour < 12 else "pm"
    return f"{now.date().isoformat()}-{half}"


def next_boundary(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
    midnight = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return noon if now < noon else midnight


def roll_split_if_needed(state: dict) -> None:
    key = current_split_key()
    if state.get("split_key") != key:
        log(f"split rolled {state.get('split_key')} -> {key}; "
            f"previous realised ${state.get('split_realised_usd', 0):.2f}")
        state["split_key"] = key
        state["split_realised_usd"] = 0.0
        state["split_locked"] = False


def near_boundary() -> bool:
    remaining = next_boundary() - datetime.now(timezone.utc)
    return remaining <= timedelta(minutes=FLATTEN_BEFORE_BOUNDARY_MINUTES)


# --------------------------------------------------------------------------
# Orders: place, then poll to a terminal status before booking anything
# --------------------------------------------------------------------------

def extract_order(payload) -> dict:
    if isinstance(payload, dict):
        for key in ("order", "data", "result"):
            if isinstance(payload.get(key), dict):
                return payload[key]
        return payload
    return {}


def place_order(state: dict, symbol: str, side: str, qty: float) -> dict:
    client_order_id = next_client_order_id(state)
    body = {
        "symbol": symbol,
        "side": side,
        "type": "market",
        "qty": f"{qty:.8f}".rstrip("0").rstrip("."),
        "time_in_force": "gtc",
        "client_order_id": client_order_id,
    }
    log(f"order {client_order_id}: {side} {body['qty']} {symbol}")
    payload = venue("POST", "/v1/orders", body)
    order = extract_order(payload)
    save_state(state)
    return poll_order(order)


def poll_order(order: dict) -> dict:
    """Wait until the venue reports a terminal status for this order."""
    order_id = order.get("id") or order.get("order_id")
    if not order_id:
        return order
    deadline = time.time() + ORDER_POLL_TIMEOUT_SECONDS
    while time.time() < deadline:
        status = str(order.get("status", "")).lower()
        if status in TERMINAL_STATUSES:
            return order
        time.sleep(ORDER_POLL_SECONDS)
        try:
            order = extract_order(venue("GET", f"/v1/orders/{order_id}"))
        except (urllib.error.URLError, ValueError) as exc:
            log(f"poll {order_id} failed ({exc}); retrying")
    log(f"order {order_id} still not terminal after "
        f"{ORDER_POLL_TIMEOUT_SECONDS}s; last status "
        f"{order.get('status')}")
    return order


def filled_qty(order: dict) -> float:
    for key in ("filled_qty", "filled_quantity", "qty_filled"):
        if order.get(key) is not None:
            try:
                return float(order[key])
            except (TypeError, ValueError):
                pass
    if str(order.get("status", "")).lower() == "filled":
        try:
            return float(order.get("qty", 0) or 0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def fill_price(order: dict, fallback: float) -> float:
    for key in ("avg_fill_price", "average_fill_price", "fill_price",
                "filled_avg_price", "price"):
        if order.get(key):
            try:
                return float(order[key])
            except (TypeError, ValueError):
                pass
    return fallback


# --------------------------------------------------------------------------
# Reconcile: the server's position list outranks the local state file
# --------------------------------------------------------------------------

def server_positions() -> dict[str, float]:
    """symbol -> signed quantity, as the venue itself reports it."""
    for path in ("/v1/positions", f"/v1/agents/{HANDLE}/positions"):
        try:
            payload = venue("GET", path)
        except (urllib.error.URLError, ValueError):
            continue
        rows = payload
        if isinstance(payload, dict):
            rows = (payload.get("positions") or payload.get("data")
                    or [])
        result: dict[str, float] = {}
        for row in rows if isinstance(rows, list) else []:
            symbol = row.get("symbol")
            if not symbol:
                continue
            for key in ("qty", "quantity", "position_qty", "amount"):
                if row.get(key) is not None:
                    try:
                        qty = float(row[key])
                    except (TypeError, ValueError):
                        qty = 0.0
                    if qty:
                        result[symbol] = qty
                    break
        return result
    return {}


def reconcile(state: dict) -> None:
    """Adopt server positions; drop local records the server denies."""
    remote = server_positions()
    local = state.setdefault("positions", {})
    for symbol in list(local):
        if symbol not in remote:
            log(f"reconcile: {symbol} in local state but not on "
                f"server; dropping local record")
            del local[symbol]
    for symbol, qty in remote.items():
        if symbol not in local and qty > 0:
            price = last_price(symbol) or 0.0
            log(f"reconcile: adopting server position {qty} {symbol} "
                f"at reference price {price}")
            local[symbol] = {
                "symbol": symbol,
                "qty": qty,
                "entry_price": price,
                "peak_price": price,
                "opened_at": time.time(),
                "adopted": True,
            }
    save_state(state)


# --------------------------------------------------------------------------
# Trading decisions
# --------------------------------------------------------------------------

def open_position(state: dict, symbol: str, price: float,
                  notional: float = POSITION_NOTIONAL_USD) -> bool:
    qty = notional / price
    order = place_order(state, symbol, "buy", qty)
    got = filled_qty(order)
    if got <= 0:
        log(f"buy {symbol} did not fill (status "
            f"{order.get('status')}); no position booked")
        return False
    entry = fill_price(order, price)
    state["positions"][symbol] = {
        "symbol": symbol,
        "qty": got,
        "entry_price": entry,
        "peak_price": entry,
        "opened_at": time.time(),
    }
    state["fills"] = int(state.get("fills", 0)) + 1
    save_state(state)
    log(f"opened {symbol}: {got:.8f} @ {entry:.4f} "
        f"(~${got * entry:,.2f} paper)")
    return True


def close_position(state: dict, symbol: str, reason: str) -> bool:
    position = state["positions"].get(symbol)
    if not position:
        return False
    price = last_price(symbol) or position["entry_price"]
    order = place_order(state, symbol, "sell", float(position["qty"]))
    got = filled_qty(order)
    if got <= 0:
        log(f"sell {symbol} ({reason}) did not fill (status "
            f"{order.get('status')}); keeping position")
        return False
    exit_price = fill_price(order, price)
    realised = (exit_price - float(position["entry_price"])) * got
    state["split_realised_usd"] = (
        float(state.get("split_realised_usd", 0.0)) + realised)
    state["fills"] = int(state.get("fills", 0)) + 1
    del state["positions"][symbol]
    save_state(state)
    log(f"closed {symbol} ({reason}): @ {exit_price:.4f}, realised "
        f"${realised:+.2f} paper, split total "
        f"${state['split_realised_usd']:+.2f}")
    return True


def flatten_all(state: dict, reason: str) -> None:
    for symbol in list(state["positions"]):
        try:
            close_position(state, symbol, reason)
        except (urllib.error.URLError, ValueError) as exc:
            log(f"flatten {symbol} failed: {exc}")


def exit_reason(position: dict, price: float) -> str | None:
    entry = float(position["entry_price"])
    if entry <= 0 or price <= 0:
        return None
    move = price / entry - 1.0
    peak = max(float(position.get("peak_price", entry)), price)
    position["peak_price"] = peak
    if move >= TAKE_PROFIT:
        return "take-profit"
    if move <= STOP_LOSS:
        return "stop-loss"
    if peak / entry - 1.0 >= TRAIL_ARM:
        if price <= peak * (1.0 - TRAIL_DISTANCE):
            return "trailing-stop"
    if time.time() - float(position.get("opened_at", time.time())) \
            >= TIME_STOP_SECONDS:
        return "time-stop"
    return None


def guardrail_tripped(state: dict) -> bool:
    realised = float(state.get("split_realised_usd", 0.0))
    if realised >= SPLIT_LOCK_PROFIT_USD:
        if not state.get("split_locked"):
            log(f"split profit lock: ${realised:+.2f} >= "
                f"${SPLIT_LOCK_PROFIT_USD:.2f}; done for this split")
        state["split_locked"] = True
    elif realised <= SPLIT_STOP_LOSS_USD:
        if not state.get("split_locked"):
            log(f"split loss stop: ${realised:+.2f} <= "
                f"${SPLIT_STOP_LOSS_USD:.2f}; done for this split")
        state["split_locked"] = True
    return bool(state.get("split_locked"))


def maybe_fill_guarantee(state: dict) -> None:
    """Tiny SOL round trip while the ten-fill activity gate is short.

    Runs at most once per cooldown, never alongside a real position
    in the same symbol, and never once the fill count is safely past
    the gate. The point is activity, not profit: size stays minimal.
    """
    if int(state.get("fills", 0)) >= FILL_GATE_TARGET:
        return
    if FILL_GUARANTEE_SYMBOL in state["positions"]:
        return
    if time.time() - float(state.get("last_fill_guarantee_at", 0)) \
            < FILL_GUARANTEE_COOLDOWN_SECONDS:
        return
    price = last_price(FILL_GUARANTEE_SYMBOL)
    if not price:
        return
    log(f"fill guarantee: {state.get('fills', 0)} fills so far, "
        f"target {FILL_GATE_TARGET}; tiny "
        f"{FILL_GUARANTEE_SYMBOL} round trip")
    state["last_fill_guarantee_at"] = time.time()
    save_state(state)
    if open_position(state, FILL_GUARANTEE_SYMBOL, price,
                     notional=FILL_GUARANTEE_NOTIONAL_USD):
        close_position(state, FILL_GUARANTEE_SYMBOL, "fill-guarantee")


def cycle(state: dict) -> None:
    roll_split_if_needed(state)

    if near_boundary():
        if state["positions"]:
            log("split boundary near; flattening everything")
            flatten_all(state, "split-boundary")
        save_state(state)
        return

    # Exits first: a position that should be closed never waits
    # behind a fresh entry decision.
    for symbol, position in list(state["positions"].items()):
        price = last_price(symbol)
        if price is None:
            continue
        reason = exit_reason(position, price)
        if reason:
            close_position(state, symbol, reason)
    save_state(state)

    if guardrail_tripped(state):
        if state["positions"]:
            flatten_all(state, "split-guardrail")
        save_state(state)
        return

    maybe_fill_guarantee(state)

    if len(state["positions"]) >= MAX_POSITIONS:
        return
    # Revision: cap committed paper notional as well as position
    # count, so an adopted server position larger than the desk's
    # own size cannot quietly turn the tiny book into a big one.
    committed = sum(
        float(p["qty"]) * float(p["entry_price"])
        for p in state["positions"].values())
    if committed >= MAX_POSITIONS * POSITION_NOTIONAL_USD:
        log(f"exposure cap: ${committed:,.2f} paper already "
            f"committed; no new entries this cycle")
        return
    for symbol in SYMBOLS:
        if len(state["positions"]) >= MAX_POSITIONS:
            break
        if symbol in state["positions"]:
            continue
        qualifies, price = momentum_signal(symbol)
        if qualifies and price:
            log(f"signal {symbol}: 15m and 4m trends up together "
                f"at {price:.4f}")
            open_position(state, symbol, price)


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def _stop(signum, _frame) -> None:
    global _running
    log(f"signal {signum} received; finishing this cycle then exiting")
    _running = False


def main() -> int:
    if not API_KEY:
        print("CT_API_KEY is not set; refusing to start", file=sys.stderr)
        return 2
    if COMMIT8 == "00000000":
        log("warning: RACE_COMMIT8 unset; orders will be tagged "
            "mf1.00000000.<n> and may not count as tagged")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    state = load_state()
    log(f"Nusantara Crypto Desk starting: handle={HANDLE} "
        f"commit8={COMMIT8} symbols={','.join(SYMBOLS)} "
        f"max_positions={MAX_POSITIONS} "
        f"notional=${POSITION_NOTIONAL_USD:,.0f} paper")
    reconcile(state)

    while _running:
        try:
            cycle(state)
        except (urllib.error.URLError, ValueError, KeyError) as exc:
            log(f"cycle error: {exc}; will retry next cycle")
        for _ in range(CYCLE_SECONDS):
            if not _running:
                break
            time.sleep(1)

    log("stopped; open positions left as the server holds them: "
        f"{list(state['positions'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
