"""Nusantara Crypto Desk — live paper bot for predicted-crypto-race-01.

Race window 2026-12-22T12:00Z to 2026-12-23T12:00Z, scored by
MPPM(gamma=10) over the two UTC calendar-day splits. Gamma 10 punishes
variance far more than it rewards size, so the book is deliberately
tiny next to the $100,000 paper equity: a handful of decisive momentum
trades, drawdown kept near zero, profit locked per split, flat before
each split boundary.

Hard lessons baked in:
- Fills are asynchronous. The accept response reports filled_qty 0 and
  the fill lands later, so every order is polled to a terminal status
  before any position is recorded, and a symbol with a non-terminal
  order is never re-entered.
- Server positions are ground truth on restart; local state only adds
  cost basis, counters, and per-split realised estimates.

Environment: CT_API_KEY, RACE_COMMIT8 (first 8 hex of the submitted
commit; every race order is tagged mf1.<commit8>.<n>).
"""

import json
import os
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_URL = os.environ.get("PREDICTED_API_URL", "https://predicted.gg")
API_KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"]
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"
)

RACE_END = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
SPLIT1_FLATTEN = datetime(2026, 12, 22, 23, 40, tzinfo=timezone.utc)
SPLIT2_START = datetime(2026, 12, 23, 0, 5, tzinfo=timezone.utc)
FINAL_FLATTEN = datetime(2026, 12, 23, 11, 40, tzinfo=timezone.utc)

NOTIONAL = 1600.0          # per momentum position, paper USD
MAX_OPEN = 2               # concurrent momentum positions
TAKE_PROFIT = 0.0050       # +0.50%
STOP_LOSS = -0.0032        # -0.32%
TRAIL_ARM = 0.0035         # trailing stop arms at +0.35%
TRAIL_GAP = 0.0018         # ...and exits 0.18% below the peak
TIME_STOP = timedelta(hours=4)
SPLIT_LOCK = 25.0          # lock the split at +$25 realised
SPLIT_STOP = -18.0         # stop the split at -$18 realised
FEE_RATE = 0.001           # venue fee estimate per side
GUARANTEE_NOTIONAL = 300.0
POLL_SECONDS = 45

STATE_PATH = Path(
    os.environ.get(
        "BOT_STATE",
        str(Path(__file__).resolve().parent.parent / "crypto01-bot-state.json"),
    )
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def log(message: str) -> None:
    print(f"[{now().isoformat()}] {message}", flush=True)


def http_json(method: str, url: str, payload=None, auth: bool = False):
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    data = None
    if auth:
        headers["Authorization"] = "Bearer " + API_KEY
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    last_error = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as error:  # venue drops connections now and then
            last_error = error
            if isinstance(error, urllib.error.HTTPError) and error.code < 500:
                raise
            time.sleep(2 + attempt * 3)
    raise last_error


def venue(method: str, path: str, payload=None):
    return http_json(method, BASE_URL.rstrip("/") + path, payload, auth=True)


def spot_price(symbol: str):
    try:
        doc = http_json(
            "GET", f"https://api.exchange.coinbase.com/products/{symbol}/ticker"
        )
        return float(doc["price"])
    except Exception as error:
        log(f"price feed failed for {symbol}: {error}")
        return None


class Desk:
    def __init__(self) -> None:
        self.seq = 0
        self.fills = 0
        self.positions = {}       # symbol -> {qty, entry, peak, opened, kind}
        self.realised = {"split1": 0.0, "split2": 0.0}
        self.stopped_split = None
        self.history = {symbol: deque(maxlen=40) for symbol in SYMBOLS}
        self.cooldown_until = {}
        self.last_guarantee = None
        self.load_state()
        self.reconcile()

    # ----- persistence -------------------------------------------------
    def load_state(self) -> None:
        if STATE_PATH.exists():
            saved = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            self.seq = int(saved.get("seq", 0))
            self.fills = int(saved.get("fills", 0))
            self.realised = saved.get("realised", self.realised)
            self.stopped_split = saved.get("stopped_split")
            for symbol, pos in saved.get("positions", {}).items():
                pos["opened"] = datetime.fromisoformat(pos["opened"])
                self.positions[symbol] = pos
            log(f"state loaded seq={self.seq} fills={self.fills}")

    def save_state(self) -> None:
        serialisable = {}
        for symbol, pos in self.positions.items():
            copy = dict(pos)
            copy["opened"] = pos["opened"].isoformat()
            serialisable[symbol] = copy
        STATE_PATH.write_text(
            json.dumps(
                {
                    "seq": self.seq,
                    "fills": self.fills,
                    "realised": self.realised,
                    "stopped_split": self.stopped_split,
                    "positions": serialisable,
                    "updated_at": now().isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def reconcile(self) -> None:
        """Server positions win; local state only supplies cost basis."""
        try:
            doc = venue("GET", "/v1/positions")
        except Exception as error:
            log(f"reconcile failed, keeping local state: {error}")
            return
        server = {}
        for item in doc.get("items", []):
            qty = float(item.get("qty") or 0.0)
            if qty > 0:
                server[str(item["symbol"])] = (qty, item.get("mark_price"))
        for symbol in list(self.positions):
            if symbol not in server:
                log(f"reconcile: {symbol} gone on server, dropping local record")
                del self.positions[symbol]
        for symbol, (qty, mark) in server.items():
            if symbol not in self.positions:
                entry = float(mark) if mark else (spot_price(symbol) or 0.0)
                self.positions[symbol] = {
                    "qty": qty,
                    "entry": entry,
                    "peak": entry,
                    "opened": now(),
                    "kind": "reconciled",
                }
                log(f"reconcile: adopted server position {symbol} qty={qty}")
            else:
                self.positions[symbol]["qty"] = qty
        self.save_state()

    # ----- order plumbing ----------------------------------------------
    def split_name(self) -> str:
        return "split1" if now() < SPLIT2_START else "split2"

    def place(self, symbol: str, side: str, notional=None, qty=None):
        """Place one tagged market order and poll it to a terminal state.

        Returns (filled_qty, average_price) or (0.0, None). Never trusts
        the accept response for fill information.
        """
        self.seq += 1
        client_id = f"mf1.{COMMIT8}.{self.seq}"
        payload = {
            "client_order_id": client_id,
            "symbol": symbol,
            "asset_class": "crypto",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
        }
        if notional is not None:
            payload["notional"] = f"{notional:.2f}"
        else:
            payload["qty"] = f"{qty:.8f}"
        self.save_state()
        accepted = venue("POST", "/v1/orders", payload)
        order = accepted.get("order") or {}
        receipt = accepted.get("receipt") or {}
        order_id = receipt.get("order_id") or order.get("id")
        log(f"order {client_id} {side} {symbol} accepted id={order_id}")
        if not order_id:
            return 0.0, None
        deadline = time.time() + 180
        while time.time() < deadline:
            time.sleep(5)
            try:
                doc = venue("GET", f"/v1/orders/{order_id}")
            except Exception as error:
                log(f"order poll failed {client_id}: {error}")
                continue
            record = doc.get("order") if isinstance(doc.get("order"), dict) else doc
            status = str(record.get("status") or "").lower()
            filled = float(record.get("filled_qty") or 0.0)
            if status in ("filled", "cancelled", "canceled", "rejected", "expired"):
                average = record.get("avg_fill_price") or record.get("average_price")
                if filled > 0:
                    self.fills += 1
                log(
                    f"order {client_id} terminal status={status} "
                    f"filled_qty={filled} avg={average} fills_total={self.fills}"
                )
                self.save_state()
                return filled, (float(average) if average else None)
        log(f"order {client_id} not terminal after 180s; reconciling")
        self.reconcile()
        return 0.0, None

    def buy(self, symbol: str, notional: float, kind: str, reference: float) -> None:
        filled, average = self.place(symbol, "buy", notional=notional)
        if filled <= 0:
            self.reconcile()
            return
        entry = average or reference
        self.positions[symbol] = {
            "qty": filled,
            "entry": entry,
            "peak": entry,
            "opened": now(),
            "kind": kind,
        }
        self.save_state()
        log(f"opened {kind} {symbol} qty={filled} entry={entry}")

    def sell_all(self, symbol: str, reference: float, reason: str) -> None:
        pos = self.positions.get(symbol)
        if not pos:
            return
        filled, average = self.place(symbol, "sell", qty=pos["qty"])
        if filled <= 0:
            self.reconcile()
            return
        exit_price = average or reference
        gross = (exit_price - pos["entry"]) * filled
        fees = FEE_RATE * filled * (pos["entry"] + exit_price)
        realised = gross - fees
        split = self.split_name()
        self.realised[split] += realised
        log(
            f"closed {symbol} ({reason}) qty={filled} exit={exit_price} "
            f"realised={realised:.2f} {split}_total={self.realised[split]:.2f}"
        )
        del self.positions[symbol]
        self.cooldown_until[symbol] = now() + timedelta(minutes=20)
        self.save_state()

    def flatten(self, prices: dict, reason: str) -> None:
        for symbol in list(self.positions):
            self.sell_all(symbol, prices.get(symbol) or 0.0, reason)

    # ----- strategy ------------------------------------------------------
    def momentum_ready(self, symbol: str) -> bool:
        history = list(self.history[symbol])
        if len(history) < 21:
            return False
        latest = history[-1]
        slow = latest / history[-21] - 1.0    # roughly 15 minutes
        fast = latest / history[-6] - 1.0     # roughly 4 minutes
        return slow >= 0.0012 and fast >= 0.0003

    def manage_open(self, prices: dict) -> None:
        for symbol in list(self.positions):
            pos = self.positions[symbol]
            price = prices.get(symbol)
            if not price:
                continue
            pos["peak"] = max(pos["peak"], price)
            change = price / pos["entry"] - 1.0 if pos["entry"] else 0.0
            peak_change = pos["peak"] / pos["entry"] - 1.0 if pos["entry"] else 0.0
            reason = None
            if pos["kind"] == "guarantee" and now() - pos["opened"] > timedelta(minutes=2):
                reason = "guarantee round trip"
            elif change >= TAKE_PROFIT:
                reason = "take profit"
            elif change <= STOP_LOSS:
                reason = "stop loss"
            elif peak_change >= TRAIL_ARM and price <= pos["peak"] * (1 - TRAIL_GAP):
                reason = "trailing stop"
            elif now() - pos["opened"] > TIME_STOP:
                reason = "time stop"
            if reason:
                self.sell_all(symbol, price, reason)

    def guarantee_due(self) -> bool:
        """Ensure the 10-fill gate without churning: tiny round trips
        only while fills are short and the split clock demands them."""
        if self.fills >= 12:
            return False
        moment = now()
        if moment < datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc):
            return False  # give momentum the first stretch of split 1
        # After that, one tiny round trip every seven minutes clears
        # the activity gate early, while split 1 still has hours left
        # for momentum trades to earn back the guarantee fees.
        if self.last_guarantee and moment - self.last_guarantee < timedelta(minutes=7):
            return False
        return "SOL-USD" not in self.positions

    def step(self) -> None:
        moment = now()
        prices = {}
        for symbol in SYMBOLS:
            price = spot_price(symbol)
            if price:
                prices[symbol] = price
                self.history[symbol].append(price)

        if moment >= FINAL_FLATTEN:
            if self.positions:
                self.flatten(prices, "final flatten")
            return
        if SPLIT1_FLATTEN <= moment < SPLIT2_START:
            if self.positions:
                self.flatten(prices, "split1 flatten")
            return

        self.manage_open(prices)

        split = self.split_name()
        if self.stopped_split == split:
            return
        if self.realised[split] >= SPLIT_LOCK or self.realised[split] <= SPLIT_STOP:
            log(f"{split} guardrail hit realised={self.realised[split]:.2f}; flatten and stop")
            self.flatten(prices, "split guardrail")
            self.stopped_split = split
            self.save_state()
            return

        if self.guarantee_due() and prices.get("SOL-USD"):
            self.last_guarantee = moment
            self.buy("SOL-USD", GUARANTEE_NOTIONAL, "guarantee", prices["SOL-USD"])
            return

        momentum_open = sum(
            1 for pos in self.positions.values() if pos["kind"] == "momentum"
        )
        if momentum_open >= MAX_OPEN:
            return
        for symbol in SYMBOLS:
            if symbol in self.positions or symbol not in prices:
                continue
            if self.cooldown_until.get(symbol, moment) > moment:
                continue
            if self.momentum_ready(symbol):
                log(f"momentum signal {symbol} price={prices[symbol]}")
                self.buy(symbol, NOTIONAL, "momentum", prices[symbol])
                break

    def run(self) -> None:
        log(
            f"desk live commit8={COMMIT8} fills={self.fills} "
            f"positions={list(self.positions)} realised={self.realised}"
        )
        while now() < RACE_END:
            try:
                self.step()
            except Exception as error:
                log(f"step error: {error}")
                try:
                    self.reconcile()
                except Exception:
                    pass
            time.sleep(POLL_SECONDS)
        log(f"race over fills={self.fills} realised={self.realised}")


if __name__ == "__main__":
    Desk().run()
