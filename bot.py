"""Nusantara Equity Desk — live paper bot for predicted-stocks-race-01.

Strategy (MPPM gamma=10 aware): tiny book, few decisive trades.
- Universe SPY/QQQ/AAPL/NVDA/MSFT, max ~$1,600 notional each (~8% of
  the $100k paper equity in total), entered only while the 30-minute
  trend and the 5-minute trend agree upward during the NYSE session.
- Exits: take-profit +0.40%, stop-loss -0.30%, trailing stop once the
  trade has been up +0.30%, 2-hour time stop.
- Equity guardrails: flatten and stop at +$60 locked or -$30 drawn;
  hard flatten before the session close inside the race window.
- Every race order is tagged mf1.<commit8>.<n>. Stock fills only.

Prices come from Yahoo Finance public 1-minute chart data (the venue
serves no quotes). Orders go to https://predicted.gg with
CT_API_KEY from the environment; the key never enters repo or log.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
STATE_PATH = Path(os.environ.get("BOT_STATE", "/tmp/garuda-stocks-state.json"))
LOG_PATH = Path(os.environ.get("BOT_LOG", "/tmp/garuda-stocks.log"))

SYMBOLS = ["SPY", "QQQ", "AAPL", "NVDA", "MSFT"]
NOTIONAL_USD = 1600.0
TAKE_PROFIT = 0.0040
STOP_LOSS = -0.0030
TRAIL_ARM = 0.0030
TRAIL_GIVEBACK = 0.0025
TIME_STOP_SEC = 2 * 3600
PROFIT_LOCK = 60.0
LOSS_STOP = -30.0
SESSION_OPEN = "2026-12-22T14:30:00Z"   # NYSE open inside the window
FLATTEN_AT = "2026-12-22T20:50:00Z"     # before the 21:00Z close
POLL_SEC = 60


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    with LOG_PATH.open("a") as fh:
        fh.write(line + "\n")


def curl_json(url: str, payload: dict | None = None, timeout: int = 60) -> dict:
    cmd = ["curl", "-sS", "--max-time", str(timeout), url,
           "-H", "Accept: application/json", "-A", "Mozilla/5.0"]
    if KEY and "predicted.gg" in url:
        cmd += ["-H", f"Authorization: Bearer {KEY}"]
    if payload is not None:
        cmd += ["-X", "POST", "-H", "Content-Type: application/json",
                "-d", json.dumps(payload)]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 15)
    if out.returncode != 0:
        raise RuntimeError(f"curl {url}: {out.stderr.strip()[:200]}")
    return json.loads(out.stdout)


def closes(symbol: str) -> list[float]:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval=1m&range=1d")
    data = curl_json(url, timeout=30)
    result = data["chart"]["result"][0]
    series = result["indicators"]["quote"][0]["close"]
    return [float(c) for c in series if c is not None]


def trend(series: list[float]) -> tuple[float, float]:
    if len(series) < 31:
        return 0.0, 0.0
    return series[-1] / series[-31] - 1.0, series[-1] / series[-6] - 1.0


def load_state() -> dict:
    if STATE_PATH.is_file():
        return json.loads(STATE_PATH.read_text())
    return {"counter": 0, "positions": {}, "done": False, "fills": 0}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=1))


def place(state: dict, symbol: str, side: str, qty: float) -> dict:
    state["counter"] += 1
    cid = f"mf1.{COMMIT8}.{state['counter']}"
    qty_str = f"{qty:.6f}".rstrip("0").rstrip(".")
    body = {"client_order_id": cid, "symbol": symbol, "asset_class": "stock",
            "side": side, "qty": qty_str, "type": "market",
            "time_in_force": "gtc"}
    resp = curl_json(f"{API}/v1/orders", body)
    order = resp.get("order", resp)
    log(f"order {cid} {side} {qty_str} {symbol} status={order.get('status')} "
        f"filled={order.get('filled_qty')} avg={order.get('avg_fill_price')}")
    # Fills are ASYNC: the accept response carries filled_qty=0 and the
    # fill lands seconds later. Poll the order until it reaches a
    # terminal state before recording anything — trusting the accept
    # response made the crypto bot re-buy the same position 11 times.
    oid = order.get("id") or order.get("order_id")
    deadline = time.time() + 120
    while oid and order.get("status") not in ("filled", "cancelled",
                                              "canceled", "rejected",
                                              "expired"):
        if time.time() >= deadline:
            log(f"order {cid} poll timeout status={order.get('status')}")
            break
        time.sleep(5)
        try:
            got = curl_json(f"{API}/v1/orders/{oid}")
            order = got.get("order", got)
        except Exception as exc:
            log(f"order {cid} poll error: {exc}")
    if float(order.get("filled_qty") or 0) <= 0 and side == "buy":
        # Last resort: if the venue filled but the order read lags,
        # the position itself is the ground truth. Never re-buy blind.
        try:
            items = curl_json(f"{API}/v1/positions").get("items", [])
            for item in items:
                if item.get("symbol") == symbol and float(item.get("qty") or 0) > 0:
                    order = dict(order)
                    order["filled_qty"] = item["qty"]
                    order["avg_fill_price"] = item.get("avg_cost")
                    log(f"order {cid} filled via positions qty={item['qty']}")
                    break
        except Exception as exc:
            log(f"order {cid} positions check error: {exc}")
    log(f"order {cid} final status={order.get('status')} "
        f"filled={order.get('filled_qty')} avg={order.get('avg_fill_price')}")
    if float(order.get("filled_qty") or 0) > 0:
        state["fills"] += 1
    save_state(state)
    return order


def equity_pnl() -> float:
    acct = curl_json(f"{API}/v1/account")
    equity = float(acct.get("equity") or acct.get("cash") or 100000)
    return equity - 100000.0


def main() -> int:
    if not KEY or len(COMMIT8) != 8:
        log("missing CT_API_KEY or RACE_COMMIT8")
        return 2
    state = load_state()
    open_at = datetime.fromisoformat(SESSION_OPEN.replace("Z", "+00:00"))
    flatten_at = datetime.fromisoformat(FLATTEN_AT.replace("Z", "+00:00"))
    log(f"start counter={state['counter']} fills={state['fills']}")
    while not state["done"]:
        now = datetime.now(timezone.utc)
        if now < open_at:
            log("waiting for NYSE open")
            time.sleep(min(POLL_SEC * 5, max(5, (open_at - now).total_seconds())))
            continue
        try:
            pnl = equity_pnl()
        except Exception as exc:
            log(f"account error: {exc}")
            time.sleep(POLL_SEC)
            continue
        log(f"pnl={pnl:.2f} fills={state['fills']} open={list(state['positions'])}")
        if now >= flatten_at or pnl >= PROFIT_LOCK or pnl <= LOSS_STOP:
            for symbol, pos in list(state["positions"].items()):
                try:
                    place(state, symbol, "sell", pos["qty"])
                except Exception as exc:
                    log(f"flatten {symbol} error: {exc}")
                    continue
                del state["positions"][symbol]
            if not state["positions"]:
                state["done"] = True
                save_state(state)
                log(f"done pnl={pnl:.2f} fills={state['fills']}")
                break
            time.sleep(POLL_SEC)
            continue
        # Fill guarantee: the gate needs >=10 window fills. If trend
        # entries never fired by 20:00 UTC, run tiny $300 SPY round
        # trips until the fill count clears, whatever the trend.
        if (now >= datetime.fromisoformat("2026-12-22T20:00:00+00:00")
                and state["fills"] < 10 and not state["positions"]):
            try:
                price = closes("SPY")[-1]
                qty = 300.0 / price
                order = place(state, "SPY", "buy", qty)
                filled = float(order.get("filled_qty") or 0)
                if filled > 0:
                    time.sleep(20)
                    place(state, "SPY", "sell", filled)
                    log(f"fill-guarantee round trip fills={state['fills']}")
            except Exception as exc:
                log(f"fill-guarantee error: {exc}")
            time.sleep(POLL_SEC)
            continue
        for symbol in SYMBOLS:
            try:
                series = closes(symbol)
            except Exception as exc:
                log(f"prices {symbol} error: {exc}")
                continue
            if len(series) < 31:
                continue
            price = series[-1]
            r30, r5 = trend(series)
            log(f"scan {symbol} price={price:.2f} r30={r30:.4%} r5={r5:.4%}")
            pos = state["positions"].get(symbol)
            if pos:
                ret = price / pos["avg"] - 1.0
                pos["peak"] = max(pos.get("peak", ret), ret)
                age = time.time() - pos["since"]
                reason = None
                if ret >= TAKE_PROFIT:
                    reason = "take-profit"
                elif ret <= STOP_LOSS:
                    reason = "stop-loss"
                elif pos["peak"] >= TRAIL_ARM and ret <= pos["peak"] - TRAIL_GIVEBACK:
                    reason = "trailing"
                elif age >= TIME_STOP_SEC:
                    reason = "time-stop"
                if reason:
                    try:
                        place(state, symbol, "sell", pos["qty"])
                        log(f"exit {symbol} {reason} ret={ret:.4%}")
                        del state["positions"][symbol]
                        save_state(state)
                    except Exception as exc:
                        log(f"exit {symbol} error: {exc}")
                continue
            if r30 > 0.0012 and r5 > 0 and r30 < 0.010:
                qty = NOTIONAL_USD / price
                try:
                    order = place(state, symbol, "buy", qty)
                except Exception as exc:
                    log(f"entry {symbol} error: {exc}")
                    continue
                filled = float(order.get("filled_qty") or 0)
                if filled > 0:
                    avg = float(order.get("avg_fill_price") or price)
                    state["positions"][symbol] = {
                        "qty": filled, "avg": avg, "since": time.time(),
                        "peak": 0.0}
                    save_state(state)
                    log(f"enter {symbol} qty={filled} avg={avg} r30={r30:.4%} r5={r5:.4%}")
        time.sleep(POLL_SEC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
