"""Fake MetaTrader5 module for MT5 tests (no real terminal here).

Mimics the real API surface the feed / executor / runner use:
initialize, terminal_info, symbol_select, symbol_info,
symbol_info_tick, copy_rates_from_pos, copy_ticks_range,
account_info, positions_get, order_send — plus the TIMEFRAME_*,
COPY_TICKS_ALL, TRADE_ACTION_* and ORDER_* constants.

Bars are deterministic (gentle uptrend) with server-time stamps
(``time.time() + server_offset_seconds``), so the feed's UTC-offset
calibration is exercised.  Ticks come from a scriptable queue:
each ``symbol_info_tick`` call consumes the next (bid, ask,
time_offset) entry; when the script is exhausted the last price
repeats with time advancing 1s per call.
"""
import math
import re
import time
from types import SimpleNamespace

import numpy as np

_RATES_DTYPE = [
    ("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"),
    ("close", "f8"), ("tick_volume", "i8"), ("real_volume", "i8"),
    ("spread", "i8"),
]

_TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
               "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800,
               "MN1": 2592000}


class FakeMT5:
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16386
    TIMEFRAME_D1 = 16408
    TIMEFRAME_W1 = 32769
    TIMEFRAME_MN1 = 49153
    COPY_TICKS_ALL = 0
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_PENDING = 5
    TRADE_ACTION_SLTP = 6
    TRADE_ACTION_MODIFY = 7
    TRADE_ACTION_REMOVE = 8
    TRADE_ACTION_CLOSE_BY = 10
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TYPE_BUY_LIMIT = 2
    ORDER_TYPE_SELL_LIMIT = 3
    ORDER_TYPE_BUY_STOP = 4
    ORDER_TYPE_SELL_STOP = 5
    ORDER_TIME_GTC = 0
    ORDER_TIME_DAY = 1
    ORDER_TIME_SPECIFIED = 2
    ORDER_TIME_SPECIFIED_DAY = 3
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_PLACED = 10008
    TRADE_RETCODE_REQUOTE = 10004
    TRADE_RETCODE_MARKET_CLOSED = 10018
    # Symbol trade modes (SYMBOL_TRADE_MODE_*): FULL (4) is the only
    # mode in which the broker accepts new orders.
    SYMBOL_TRADE_MODE_DISABLED = 0
    SYMBOL_TRADE_MODE_CLOSEONLY = 3
    SYMBOL_TRADE_MODE_FULL = 4

    _TF_BY_CONST = {v: k for k, v in [
        ("M1", 1), ("M5", 5), ("M15", 15), ("M30", 30),
        ("H1", 16385), ("H4", 16386), ("D1", 16408),
        ("W1", 32769), ("MN1", 49153)]}

    def __init__(self, *, server_offset_seconds: int = 0,
                 base_price: float = 2000.0,
                 trade_mode: int = 0,
                 symbol_trade_mode: int = 4,
                 leverage: int = 500,
                 real_volume_on: bool = False,
                 tick_script: list | None = None,
                 symbols: list | None = None,
                 stops_level_points: int = 0,
                 freeze_level_points: int = 0,
                 digits: int = 2,
                 point: float = 0.01,
                 balance: float = 10000.0,
                 equity: float | None = None,
                 volume_min: float = 0.01,
                 volume_max: float = 50.0,
                 volume_step: float = 0.01,
                 send_script: list | None = None):
        self.server_offset_seconds = server_offset_seconds
        self.base_price = base_price
        self.trade_mode = trade_mode
        # Symbol trade mode (SYMBOL_TRADE_MODE_*): separate from the
        # ACCOUNT trade_mode above (0=demo, 2=real).  Default FULL.
        self.symbol_trade_mode = symbol_trade_mode
        self.leverage = leverage
        self.real_volume_on = real_volume_on
        self.tick_script = list(tick_script) if tick_script else []
        # Broker symbol universe: symbol_select only succeeds for a
        # listed symbol (default: plain XAUUSD, like most brokers).
        self.symbols = list(symbols) if symbols is not None else ["XAUUSD"]
        # Terminal-rule knobs for order validation (see _validate).
        self.stops_level_points = int(stops_level_points)
        self.freeze_level_points = int(freeze_level_points)
        self.digits = int(digits)
        self.point = float(point)
        # Broker volume spec knobs (digits/step variant rehearsal):
        # a step != 0.01 broker must be rehearsable, not assumed.
        self.volume_min = float(volume_min)
        self.volume_max = float(volume_max)
        self.volume_step = float(volume_step)
        # Scripted broker retcodes consumed one per order_send
        # AFTER local shape validation passes (requote 10004,
        # market closed 10018, ...): the refusal classes a shape-
        # only fake never produced.  Entries are int retcodes or
        # (retcode, comment) pairs; a scripted refusal mutates no
        # position/order state, exactly as a broker refusal.
        self.send_script = list(send_script) if send_script else []
        self.balance = float(balance)
        self.equity = float(balance if equity is None else equity)
        self._last_error = (0, "ok")
        self._tick_calls = 0
        # Fixed base for scripted ticks: identical script entries must
        # carry identical timestamps (else pump dedup is untestable).
        self._script_base = int(time.time()) + server_offset_seconds
        self.sent: list[dict] = []
        self.positions_store: list[SimpleNamespace] = []
        # Pending (unfilled) broker orders, keyed by ticket — the
        # orders_get surface the pending-order lifecycle tests use.
        self.orders_store: list[SimpleNamespace] = []
        self._ticket = 5000
        self.shutdown_called = False

    # ------------------------------------------------------------- terminal
    def initialize(self, **kw):
        return True

    def shutdown(self):
        self.shutdown_called = True

    def last_error(self):
        return self._last_error

    def terminal_info(self):
        return SimpleNamespace(connected=True, build=3815)

    def symbol_select(self, symbol, flag):
        return symbol in self.symbols

    def symbols_get(self):
        return [SimpleNamespace(name=n) for n in self.symbols]

    def symbol_info(self, symbol):
        return SimpleNamespace(
            trade_tick_value=1.0, trade_tick_size=self.point,
            volume_min=self.volume_min, volume_max=self.volume_max,
            volume_step=self.volume_step, digits=self.digits,
            point=self.point,
            filling_mode=3, trade_mode=self.symbol_trade_mode,
            trade_stops_level=self.stops_level_points,
            trade_freeze_level=self.freeze_level_points)

    # ---------------------------------------------------------------- ticks
    def _tick_now(self):
        if self._tick_calls < len(self.tick_script):
            bid, ask, off = self.tick_script[self._tick_calls]
            t = self._script_base + off
        else:
            bid = self.base_price
            ask = self.base_price + 0.30
            if self.tick_script:
                bid, ask, _ = self.tick_script[-1]
            t = self._script_base + self._tick_calls
        self._tick_calls += 1
        return bid, ask, t

    def symbol_info_tick(self, symbol):
        bid, ask, t = self._tick_now()
        return SimpleNamespace(bid=bid, ask=ask, time=t,
                               time_msc=t * 1000)

    def copy_ticks_range(self, symbol, start, end, flags):
        import math
        # Real terminal rows sit inside [start, end): truncating
        # a fractional start put row 0 before the window, and
        # the export's [start, end) filter dropped it
        # (battery13).  First row is the first whole second
        # at/after start.
        start_ts = math.ceil(start.timestamp()) \
            if hasattr(start, "timestamp") else int(start)
        rows = []
        for i in range(3):
            t = start_ts + i
            rows.append((t, self.base_price + i * 0.01,
                         self.base_price + 0.30 + i * 0.01,
                         1, 0))
        return np.array(rows, dtype=[("time", "i8"), ("bid", "f8"),
                                     ("ask", "f8"), ("volume", "i8"),
                                     ("flags", "i8")])

    # ----------------------------------------------------------------- bars
    def copy_rates_from_pos(self, symbol, timeframe, start_pos, count):
        tf = self._TF_BY_CONST.get(int(timeframe), "H1")
        tf_sec = _TF_SECONDS[tf]
        total = int(count) + int(start_pos)
        # Real MT5 bars sit on the TF grid: the newest bar is the
        # current period's open, not "now". Anchoring to raw now made
        # every elapsed second a new bar, so a warmup-cache delta
        # merge grew the frame by one row whenever the second call
        # crossed a second boundary (battery5 red).
        now_srv = int(time.time()) + self.server_offset_seconds
        end = now_srv - (now_srv % tf_sec)
        rows = []
        for i in range(total):
            # Ascending: oldest first, newest last (position 0).
            t = end - (total - 1 - i) * tf_sec
            p = self.base_price + i * 0.10 + 0.05 * ((i % 7) - 3) * 0.1
            vol = 100 + (i % 37)
            rows.append((t, p, p + 0.15, p - 0.10, p + 0.05, vol,
                         vol // 2 if self.real_volume_on else 0, 30))
        arr = np.array(rows, dtype=_RATES_DTYPE)
        if start_pos:
            return arr[len(arr) - int(start_pos) - int(count):
                       len(arr) - int(start_pos)]
        return arr[len(arr) - int(count):]

    def copy_rates_range(self, symbol, timeframe, start, end):
        return self.copy_rates_from_pos(symbol, timeframe, 0, 10)

    # ------------------------------------------------------- account / pos
    def account_info(self):
        return SimpleNamespace(balance=self.balance, equity=self.equity,
                               margin=0.0, margin_free=self.equity,
                               currency="USD", login=123456,
                               leverage=self.leverage,
                               trade_mode=self.trade_mode)

    def order_calc_margin(self, order_type, symbol, volume, price):
        """Broker margin: lots × contract (100 oz) × price / leverage
        — the owner's-bot formula, with the fake's leverage."""
        return float(volume) * 100.0 * float(price) / max(1, self.leverage)

    def positions_get(self, symbol=None, ticket=None):
        out = [p for p in self.positions_store
               if (symbol is None or p.symbol == symbol)
               and (ticket is None or p.ticket == ticket)]
        return out

    def orders_get(self, symbol=None, ticket=None):
        return [o for o in self.orders_store
                if (symbol is None or o.symbol == symbol)
                and (ticket is None or o.ticket == ticket)]

    def fill_pending(self, ticket, price):
        """Simulate the broker filling a pending order: the order
        leaves orders_get and a position with the same comment
        (GS_<identity>) appears — exactly what the runner's
        reconcile uses to recognise a fill.  Returns True on fill."""
        for o in list(self.orders_store):
            if o.ticket == ticket:
                self.orders_store.remove(o)
                # A filled pending becomes a real position: the
                # position type is BUY/SELL, never the order type.
                pos_type = self.POSITION_TYPE_BUY \
                    if o.type in (self.ORDER_TYPE_BUY_LIMIT,
                                  self.ORDER_TYPE_BUY_STOP) \
                    else self.POSITION_TYPE_SELL
                self.positions_store.append(SimpleNamespace(
                    ticket=o.ticket, symbol=o.symbol, type=pos_type,
                    volume=o.volume_current, price_open=price,
                    sl=o.sl, tp=o.tp, magic=o.magic,
                    comment=o.comment, time=0))
                return True
        return False

    # ------------------------------------------------- terminal rules
    # The fake enforces what the real terminal enforces at
    # order_send/order_check.  Lesson 2026-12-13: an invalid order
    # comment reached live because this fake accepted anything;
    # the terminal returned None + (-2, 'Invalid "comment"
    # argument') and the order died as order.unknown_broker.
    # Invalid argument -> None + last_error (-2, 'Invalid "<arg>"
    # argument'), exactly the terminal's shape.  Broker-side
    # refusals (margin, market closed) stay retcodes, not here.
    _REQUEST_KEYS = frozenset({
        "action", "symbol", "volume", "type", "price", "stoplimit",
        "sl", "tp", "deviation", "magic", "comment", "type_time",
        "type_filling", "position", "order", "expiration"})
    # Strictest terminal-safe shape (2026-12-14 live:
    # 31-char colon/hyphen comment rejected).
    _COMMENT_RE = re.compile(r"^[A-Za-z0-9_]{0,24}$")

    @staticmethod
    def _is_int(v):
        return isinstance(v, int) and not isinstance(v, bool)

    @staticmethod
    def _is_num(v):
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return False
        try:
            return math.isfinite(v)
        except OverflowError:      # math.isfinite(10**400)
            return False

    def _invalid(self, arg):
        self._last_error = (-2, f'Invalid "{arg}" argument')
        return arg

    def _price_ok(self, v, *, allow_zero=False):
        if not self._is_num(v):
            return False
        if not self._is_int(self.digits) \
                or not 0 <= self.digits <= 8:
            return False
        v = float(v)
        if v < 0 or (v == 0 and not allow_zero):
            return False
        scaled = v * (10 ** self.digits)
        return math.isfinite(scaled) \
            and abs(scaled - round(scaled)) < 1e-6

    def _validate(self, request):
        """Return the invalid argument name, or None if the
        terminal would accept the request shape."""
        if not isinstance(request, dict):
            return self._invalid("request")
        for key in request:
            if key not in self._REQUEST_KEYS:
                return self._invalid(str(key))
        action = request.get("action")
        if not self._is_int(action) or action not in (
                self.TRADE_ACTION_DEAL, self.TRADE_ACTION_PENDING,
                self.TRADE_ACTION_SLTP, self.TRADE_ACTION_MODIFY,
                self.TRADE_ACTION_REMOVE, self.TRADE_ACTION_CLOSE_BY):
            return self._invalid("action")
        if "comment" in request:
            c = request["comment"]
            if not isinstance(c, str) or not self._COMMENT_RE.match(c):
                return self._invalid("comment")
        if "magic" in request:
            m = request["magic"]
            if not self._is_int(m) or not 0 <= m < 2 ** 63:
                return self._invalid("magic")
        if "deviation" in request:
            d = request["deviation"]
            # Huge deviation was accepted: slippage tolerance
            # beyond the executor cap is an unlimited chase, and
            # the terminal shape is a bounded ulong.
            if not self._is_int(d) or not 0 <= d <= 100_000:
                return self._invalid("deviation")
        for ticket_key in ("position", "order"):
            if ticket_key in request:
                v = request[ticket_key]
                if not self._is_int(v) or not 0 < v < 2 ** 63:
                    return self._invalid(ticket_key)
        type_time = request.get("type_time", self.ORDER_TIME_GTC)
        if not self._is_int(type_time) or type_time not in (
                self.ORDER_TIME_GTC, self.ORDER_TIME_DAY,
                self.ORDER_TIME_SPECIFIED,
                self.ORDER_TIME_SPECIFIED_DAY):
            return self._invalid("type_time")
        expiration = request.get("expiration", 0)
        if type_time in (self.ORDER_TIME_SPECIFIED,
                         self.ORDER_TIME_SPECIFIED_DAY):
            if not self._is_int(expiration) \
                    or expiration <= int(time.time()):
                return self._invalid("expiration")
        elif expiration not in (0, None):
            return self._invalid("expiration")
        if action == self.TRADE_ACTION_REMOVE:
            if "order" not in request:
                return self._invalid("order")
            return None
        # Every remaining action names a symbol the broker lists.
        symbol = request.get("symbol")
        if not isinstance(symbol, str) or symbol not in self.symbols:
            return self._invalid("symbol")
        if action == self.TRADE_ACTION_SLTP:
            if "position" not in request:
                return self._invalid("position")
            for field in ("sl", "tp"):
                if field in request and not self._price_ok(
                        request[field], allow_zero=True):
                    return self._invalid(field)
            return self._stops_check(request, reference=None)
        if action == self.TRADE_ACTION_MODIFY:
            if "order" not in request:
                return self._invalid("order")
            for field in ("price", "sl", "tp"):
                if field in request and not self._price_ok(
                        request[field],
                        allow_zero=field in ("sl", "tp")):
                    return self._invalid(field)
            return None
        # DEAL / PENDING / CLOSE_BY: volume, type, price, filling.
        info = self.symbol_info(symbol)
        volume = request.get("volume")
        if not self._is_num(volume):
            return self._invalid("volume")
        # A corrupt spec (step 0/NaN/str/huge, min>max) crashed
        # the fake with ZeroDivision/TypeError instead of the
        # terminal's invalid-argument shape.
        spec = [getattr(info, f, None) for f in
                ("volume_min", "volume_max", "volume_step")]
        if not all(self._is_num(x) and float(x) > 0 for x in spec) \
                or float(spec[0]) > float(spec[1]) \
                or float(spec[2]) > float(spec[1]):
            return self._invalid("volume")
        volume = float(volume)
        steps = volume / float(info.volume_step)
        if not math.isfinite(steps) \
                or volume < float(info.volume_min) - 1e-12 \
                or volume > float(info.volume_max) + 1e-12 \
                or abs(steps - round(steps)) > 1e-9:
            return self._invalid("volume")
        otype = request.get("type")
        if action == self.TRADE_ACTION_PENDING:
            if not self._is_int(otype) or otype not in (
                    self.ORDER_TYPE_BUY_LIMIT,
                    self.ORDER_TYPE_SELL_LIMIT,
                    self.ORDER_TYPE_BUY_STOP,
                    self.ORDER_TYPE_SELL_STOP):
                return self._invalid("type")
            # Pending orders accept ONLY ORDER_FILLING_RETURN;
            # omitting it defaults to FOK in the MT5 package and
            # the terminal refuses the send locally.
            if request.get("type_filling") != self.ORDER_FILLING_RETURN:
                return self._invalid("type_filling")
        else:
            if not self._is_int(otype) or otype not in (
                    self.ORDER_TYPE_BUY, self.ORDER_TYPE_SELL):
                return self._invalid("type")
            if "type_filling" in request:
                f = request["type_filling"]
                if not self._is_int(f) or f not in (
                        self.ORDER_FILLING_FOK,
                        self.ORDER_FILLING_IOC,
                        self.ORDER_FILLING_RETURN):
                    return self._invalid("type_filling")
            if action == self.TRADE_ACTION_CLOSE_BY \
                    and "position" not in request:
                return self._invalid("position")
        # Symbol trade mode: disabled/close-only/long/short-only
        # refuse opens locally (close = DEAL with position).
        if action in (self.TRADE_ACTION_DEAL,
                      self.TRADE_ACTION_PENDING) \
                and "position" not in request:
            mode = self.symbol_trade_mode
            is_buy = otype in (self.ORDER_TYPE_BUY,
                               self.ORDER_TYPE_BUY_LIMIT,
                               self.ORDER_TYPE_BUY_STOP)
            if mode == 0 or mode == 3 \
                    or (mode == 1 and not is_buy) \
                    or (mode == 2 and is_buy):
                return self._invalid("type")
        # Partial-close remainder below volume_min is invalid.
        if action == self.TRADE_ACTION_DEAL \
                and "position" in request:
            for pos in self.positions_store:
                if pos.ticket == request["position"]:
                    remainder = round(pos.volume - volume, 8)
                    if remainder > 0 and remainder < \
                            float(info.volume_min) - 1e-12:
                        return self._invalid("volume")
        if not self._price_ok(request.get("price")):
            return self._invalid("price")
        if "stoplimit" in request and not self._price_ok(
                request["stoplimit"], allow_zero=True):
            return self._invalid("stoplimit")
        for field in ("sl", "tp"):
            if field in request and not self._price_ok(
                    request[field], allow_zero=True):
                return self._invalid(field)
        return self._stops_check(request,
                                 reference=float(request["price"]))

    def _stops_check(self, request, reference):
        """SL/TP side + distance: wrong side of the reference
        (request price for opens; exit-side market for SLTP)
        and inside trade_stops_level points are local invalid
        sl/tp, as the real terminal refuses them."""
        # Direction: order type for opens, position type for SLTP.
        otype = request.get("type")
        if otype in (self.ORDER_TYPE_BUY, self.ORDER_TYPE_BUY_LIMIT,
                     self.ORDER_TYPE_BUY_STOP):
            is_long = True
        elif otype in (self.ORDER_TYPE_SELL,
                       self.ORDER_TYPE_SELL_LIMIT,
                       self.ORDER_TYPE_SELL_STOP):
            is_long = False
        else:
            is_long = None
            for pos in self.positions_store:
                if pos.ticket == request.get("position"):
                    is_long = pos.type == self.POSITION_TYPE_BUY
        if reference is None:
            if self.tick_script:
                bid, ask, _ = self.tick_script[
                    min(self._tick_calls, len(self.tick_script) - 1)]
            else:
                bid, ask = self.base_price, self.base_price + 0.30
            reference = bid if is_long else ask \
                if is_long is not None else (bid + ask) / 2.0
        if is_long is not None:
            sl, tp = request.get("sl", 0.0), request.get("tp", 0.0)
            if self._is_num(sl) and float(sl) > 0 and (
                    (is_long and float(sl) >= reference)
                    or (not is_long and float(sl) <= reference)):
                return self._invalid("sl")
            if self._is_num(tp) and float(tp) > 0 and (
                    (is_long and float(tp) <= reference)
                    or (not is_long and float(tp) >= reference)):
                return self._invalid("tp")
        if self.stops_level_points <= 0:
            return None
        min_dist = self.stops_level_points * self.point
        for field in ("sl", "tp"):
            v = request.get(field, 0.0)
            if self._is_num(v) and float(v) > 0 \
                    and abs(float(v) - reference) < min_dist - 1e-9:
                return self._invalid(field)
        return None

    def order_check(self, request):
        if self._validate(request) is not None:
            return None
        self._last_error = (0, "ok")
        return SimpleNamespace(retcode=0, comment="done",
                               balance=10000.0, equity=10000.0,
                               margin=0.0, margin_free=10000.0,
                               margin_level=0.0, profit=0.0)

    def order_send(self, request):
        self.sent.append(dict(request) if isinstance(request, dict)
                         else request)
        if self._validate(request) is not None:
            return None
        self._last_error = (0, "ok")
        if self.send_script:
            entry = self.send_script.pop(0)
            code, comment = entry if isinstance(entry, tuple) \
                else (entry, f"scripted retcode {entry}")
            if not self._is_int(code):
                raise ValueError(
                    f"send_script retcode must be int, got {code!r}")
            # Broker refusal: no ticket/deal/price/volume claim,
            # no state mutation — the order did not execute.
            return SimpleNamespace(retcode=code, comment=str(comment),
                                   order=0, deal=0, price=0.0,
                                   volume=0.0)
        action = request.get("action")
        if action == self.TRADE_ACTION_SLTP:
            for p in self.positions_store:
                if p.ticket == request["position"]:
                    p.sl = request.get("sl", p.sl)
                    p.tp = request.get("tp", p.tp)
            return SimpleNamespace(retcode=10009, comment="done",
                                   order=request["position"],
                                   deal=request["position"],
                                   price=0.0, volume=0.0)
        if action == self.TRADE_ACTION_MODIFY:
            for o in self.orders_store:
                if o.ticket == request["order"]:
                    o.price_open = request.get("price", o.price_open)
                    o.sl = request.get("sl", o.sl)
                    o.tp = request.get("tp", o.tp)
                    return SimpleNamespace(retcode=10009,
                                           comment="done",
                                           order=o.ticket, deal=0,
                                           price=o.price_open,
                                           volume=0.0)
            return SimpleNamespace(retcode=10006,
                                   comment="order not found",
                                   order=0, deal=0, price=0.0,
                                   volume=0.0)
        if action == self.TRADE_ACTION_DEAL and "position" in request:
            # Close (full or partial) of an open position.
            for p in list(self.positions_store):
                if p.ticket == request["position"]:
                    p.volume = round(p.volume - request["volume"], 4)
                    if p.volume <= 0:
                        self.positions_store.remove(p)
            return SimpleNamespace(retcode=10009, comment="done",
                                   order=request["position"],
                                   deal=request["position"],
                                   price=request.get("price", 0.0),
                                   volume=request.get("volume", 0.0))
        if action == self.TRADE_ACTION_DEAL:
            self._ticket += 1
            self.positions_store.append(SimpleNamespace(
                ticket=self._ticket, symbol=request["symbol"],
                type=request["type"], volume=request["volume"],
                price_open=request["price"], sl=request.get("sl", 0.0),
                tp=request.get("tp", 0.0), magic=request.get("magic", 0),
                comment=request.get("comment", ""), time=0))
            return SimpleNamespace(retcode=10009, comment="done",
                                   order=self._ticket, deal=self._ticket,
                                   price=request.get("price", 0.0),
                                   volume=request.get("volume", 0.0))
        if action == self.TRADE_ACTION_PENDING:
            self._ticket += 1
            self.orders_store.append(SimpleNamespace(
                ticket=self._ticket, symbol=request["symbol"],
                type=request["type"], volume_current=request["volume"],
                price_open=request["price"], sl=request.get("sl", 0.0),
                tp=request.get("tp", 0.0), magic=request.get("magic", 0),
                comment=request.get("comment", ""), time=0))
            return SimpleNamespace(retcode=10008, comment="placed",
                                   order=self._ticket, deal=0,
                                   price=request.get("price", 0.0),
                                   volume=request.get("volume", 0.0))
        if action == self.TRADE_ACTION_REMOVE:
            for o in list(self.orders_store):
                if o.ticket == request["order"]:
                    self.orders_store.remove(o)
                    return SimpleNamespace(retcode=10009, comment="removed",
                                           order=o.ticket, deal=0,
                                           price=0.0, volume=0.0)
            return SimpleNamespace(retcode=10006, comment="order not found",
                                   order=0, deal=0, price=0.0,
                                   volume=0.0)
        return SimpleNamespace(retcode=10009, comment="done",
                               order=0, deal=0, price=0.0, volume=0.0)


class RangeFakeMT5(FakeMT5):
    """FakeMT5 whose copy_rates_range generates bars across the window.

    The base FakeMT5 answers copy_rates_range with 10 bars regardless
    of the window; the isolated-feed export tests need a month of M1
    bars (and the other TFs) across the requested range, through the
    real worker subprocess (GS_MT5_WORKER_MT5_MODULE).  Same row
    shape as the base fake; opens land on TF boundaries in
    [start, end).
    """

    def copy_rates_range(self, symbol, timeframe, start, end):
        tf = self._TF_BY_CONST.get(int(timeframe), "H1")
        sec = _TF_SECONDS[tf]
        s = int(start.timestamp())
        e = int(end.timestamp())
        rows = []
        t = s - (s % sec)
        i = 0
        while t < e:
            p = 2000.0 + i * 0.10
            rows.append((t, p, p + 0.15, p - 0.10, p + 0.05,
                         100 + (i % 37), 0, 30))
            t += sec
            i += 1
        return np.array(rows, dtype=_RATES_DTYPE)


class SlowLoginFakeMT5(FakeMT5):
    """initialize() blocks like a slow broker login (hello stages)."""

    def __init__(self, *, login_delay=0.0, fail_times=0, **kw):
        super().__init__(**kw)
        self.login_delay = float(login_delay)
        self.fail_times = int(fail_times)
        self.initialize_calls = 0

    def initialize(self, **kw):
        self.initialize_calls += 1
        if self.login_delay:
            time.sleep(self.login_delay)
        if self.initialize_calls <= self.fail_times:
            self._last_error = (-10005, "IPC timeout (fake)")
            return False
        return True

    def account_info(self):
        info = super().account_info()
        info.server = "Exness-MT5Trial10"
        return info

    def terminal_info(self):
        return SimpleNamespace(connected=True, build=3815,
                               server="Exness-MT5Trial10")


class BlockingFakeMT5(SlowLoginFakeMT5):
    """initialize() blocks like a hung / GIL-holding native call.

    ``gil_hold`` busy-loops with a huge switch interval: an
    in-worker heartbeat THREAD starves exactly as under a
    GIL-holding C call; only the heartbeat process emits.
    """

    def __init__(self, *, block_seconds=0.0, block_forever=False,
                 gil_hold=False, fail_code=None, fail_msg="",
                 block_copy_tf=None, block_copy_seconds=0.0,
                 block_copy_forever=False, **kw):
        super().__init__(**kw)
        self.block_seconds = float(block_seconds)
        self.block_forever = bool(block_forever)
        self.gil_hold = bool(gil_hold)
        self.fail_code = fail_code
        self.fail_msg = fail_msg
        self.block_copy_tf = block_copy_tf
        self.block_copy_seconds = float(block_copy_seconds)
        self.block_copy_forever = bool(block_copy_forever)
        self.copy_calls = []

    def initialize(self, **kw):
        self.initialize_calls += 1
        if self.block_forever:
            while True:
                time.sleep(3600)
        if self.fail_code is not None:
            self._last_error = (self.fail_code, self.fail_msg)
            return False
        if self.block_seconds:
            if self.gil_hold:
                import sys
                old = sys.getswitchinterval()
                sys.setswitchinterval(3600.0)
                try:
                    end = time.monotonic() + self.block_seconds
                    while time.monotonic() < end:
                        pass
                finally:
                    sys.setswitchinterval(old)
            else:
                time.sleep(self.block_seconds)
        return True


    def copy_rates_from_pos(self, symbol, timeframe, start_pos,
                            count):
        tf = self._TF_BY_CONST.get(int(timeframe), "H1")
        self.copy_calls.append((symbol, tf, start_pos, count))
        if self.block_copy_tf in (None, tf) and (
                self.block_copy_forever
                or self.block_copy_seconds):
            if self.block_copy_forever:
                while True:
                    time.sleep(3600)
            if self.gil_hold:
                import sys
                old = sys.getswitchinterval()
                sys.setswitchinterval(3600.0)
                try:
                    end = time.monotonic() \
                        + self.block_copy_seconds
                    while time.monotonic() < end:
                        pass
                finally:
                    sys.setswitchinterval(old)
            else:
                time.sleep(self.block_copy_seconds)
        return super().copy_rates_from_pos(
            symbol, timeframe, start_pos, count)
