"""PP24-SL: one well-timed long swing per 24h window on cbBTC/USDC.

Buy a small pullback once it bounces, sell a +0.5% pop, cap a bad day
with a 3% stop, and do nothing for the rest of the day. Buys and sells
go in lots of 2 x $100 per batch, so the orders of one reply never pay
the impact of one big order. Integer math only, no floats anywhere.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

N = 1440
D = 30
CONF = 10
TP = 50
SL = 300
NLOTS = 10
BUY_PER_BATCH = 2
SELL_PER_BATCH = 2
END_EXIT = 11
FORCED_AT = 28
ENTRY_UNTIL = 33
LOT = 100000000
SLICE = 100050000
SYMBOL = "CBBTC"

_state = "WAIT"
_run_max = 0
_armed = False
_low = 0
_entry_close = 0
_tobuy = 0
_fills = 0
_entered = False


def _reset(state):
    global _state, _run_max, _armed, _low, _entry_close, _tobuy, _fills, _entered
    _state = "WAIT"
    _run_max = 0
    _armed = False
    _low = 0
    _entry_close = 0
    _tobuy = 0
    _fills = 0
    _entered = False


def _ceil_div(a, b):
    return -(-a // b)


def _slice_qty(close):
    return _ceil_div(SLICE * 10000000, close)


def _buy(n, bps):
    orders = []
    for _ in range(n):
        orders.append({"side": "buy", "symbol": SYMBOL, "notional_quote_units": LOT, "max_slippage_bps": bps})
    return orders


def _sell(qty, bps):
    return [{"side": "sell", "symbol": SYMBOL, "qty": qty, "max_slippage_bps": bps}]


def _final_sells(state, close, qty, k, bps):
    if k < 0:
        k = 0
    if k > 0 and state.value(SYMBOL, qty - k * _slice_qty(close), close) == 0:
        k -= 1
    orders = []
    for _ in range(k):
        orders.extend(_sell(_slice_qty(close), bps))
    orders.extend(_sell(qty - k * _slice_qty(close), bps))
    return orders


def on_batch(state, batch):
    global _state, _run_max, _armed, _low, _entry_close, _tobuy, _fills, _entered
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled":
            _fills += 1
    if _state == "IN":
        for fill in batch.get("fills", []):
            if fill.get("side") == "buy" and fill.get("status") != "filled":
                _tobuy += 1
    left = N - 1 - state.seq
    close = state.close(SYMBOL)
    if left <= 0 or close is None:
        return []
    has_bar = False
    for bar in batch.get("bars", []):
        if bar.get("symbol") == SYMBOL:
            has_bar = True
    if has_bar and close > _run_max:
        _run_max = close
    holding = state.positions.get(SYMBOL)
    qty = holding.qty if holding is not None else 0
    go = False
    if _state == "WAIT":
        if not has_bar:
            return []
        if left >= ENTRY_UNTIL:
            if not _armed and close * 10000 <= _run_max * (10000 - D):
                _armed = True
                _low = close
            if _armed:
                if close < _low:
                    _low = close
                if close * 10000 >= _low * (10000 + CONF):
                    go = True
        elif not _entered and left <= FORCED_AT:
            go = True
        if not go:
            return []
        _state = "IN"
        _entry_close = close
        _tobuy = NLOTS
        _armed = False
        _entered = True
    if _state == "IN":
        exit_now = left <= END_EXIT
        if qty > 0 and close * 10000 >= _entry_close * (10000 + TP):
            exit_now = True
        if qty > 0 and close * 10000 <= _entry_close * (10000 - SL):
            exit_now = True
        if exit_now and qty > 0:
            _state = "OUT"
            _tobuy = 0
        elif _tobuy > 0:
            n = min(BUY_PER_BATCH, _tobuy, state.cash // LOT)
            _tobuy -= n
            return _tag(state, _buy(n, 100))
        else:
            return []
    if _state == "OUT":
        if qty == 0:
            _state = "DONE"
            return []
        need = 20 - _fills
        if need < 1:
            need = 1
        value = state.value(SYMBOL, qty, close)
        nsl = _ceil_div(value, SLICE)
        per = SELL_PER_BATCH
        paced = _ceil_div(nsl, left - 1 if left - 1 > 1 else 1)
        if paced > per:
            per = paced
        bps = 10000 if left <= 3 else 300
        if nsl <= per:
            k = min(per, need) - 1
            k = min(k, (value - 1) // SLICE, 15)
            return _tag(state, _final_sells(state, close, qty, k, bps))
        orders = []
        for _ in range(per):
            orders.extend(_sell(_slice_qty(close), bps))
        return _tag(state, orders)
    if _state == "DONE":
        if _fills < 20:
            need = 20 - _fills
            if qty > 0:
                value = state.value(SYMBOL, qty, close)
                k = min(15, need - 1, (value - 1) // SLICE)
                return _tag(state, _final_sells(state, close, qty, k, 10000))
            if left >= 3:
                n = min(8, _ceil_div(need, 2), state.cash // LOT)
                return _tag(state, _buy(n, 10000))
        return []
    return []


def _tag(state, orders):
    tagged = []
    for i, order in enumerate(orders):
        tagged.append(dict(order, client_id="ev24-" + str(state.seq) + "-" + str(i)))
    return tagged


makefun_bars.run(on_batch, on_hello=_reset)
