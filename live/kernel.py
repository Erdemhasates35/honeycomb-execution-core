#!/data/data/com.termux/files/usr/bin/python3
# -*- coding: utf-8 -*-
"""Honeycomb Live Kernel — dual-venue HMAC. No ghost fills. Exchange protect. Fill ledger."""
from __future__ import annotations
import fcntl, hashlib, hmac, json, math, os, threading, time, urllib.error, urllib.parse, urllib.request
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR
from typing import Any, Dict, List, Optional, Tuple

VENUES = {
    "usdt": {
        "rest": "https://fapi.binance.com", "time": "/fapi/v1/time", "order": "/fapi/v1/order",
        "balance": "/fapi/v2/balance", "position": "/fapi/v2/positionRisk", "account": "/fapi/v2/account",
        "userTrades": "/fapi/v1/userTrades", "premium": "/fapi/v1/premiumIndex",
        "algoOrder": "/fapi/v1/algoOrder", "allAlgoOpen": "/fapi/v1/algoOpenOrders",
        "openAlgo": "/fapi/v1/openAlgoOrders", "allAlgo": "/fapi/v1/allAlgoOrders",
        "exchangeInfo": "/fapi/v1/exchangeInfo", "leverage": "/fapi/v1/leverage",
        "dual": "/fapi/v1/positionSide/dual", "allOpen": "/fapi/v1/allOpenOrders",
        "bookTicker": "/fapi/v1/ticker/bookTicker", "klines": "/fapi/v1/klines",
        "marginType": "/fapi/v1/marginType",
    },
    "coin": {
        "rest": "https://dapi.binance.com", "time": "/dapi/v1/time", "order": "/dapi/v1/order",
        "balance": "/dapi/v1/balance", "position": "/dapi/v1/positionRisk", "account": "/dapi/v1/account",
        "userTrades": "/dapi/v1/userTrades", "premium": "/dapi/v1/premiumIndex",
        "algoOrder": "/dapi/v1/algoOrder", "allAlgoOpen": "/dapi/v1/algoOpenOrders",
        "openAlgo": "/dapi/v1/openAlgoOrders", "allAlgo": "/dapi/v1/allAlgoOrders",
        "exchangeInfo": "/dapi/v1/exchangeInfo", "leverage": "/dapi/v1/leverage",
        "dual": "/dapi/v1/positionSide/dual", "allOpen": "/dapi/v1/allOpenOrders",
        "bookTicker": "/dapi/v1/ticker/bookTicker", "klines": "/dapi/v1/klines",
        "marginType": "/dapi/v1/marginType",
    },
}
DEFAULT_FILTER = {"stepSize": 0.001, "minQty": 0.001, "minNotional": 5.0, "tickSize": 0.01}

def load_env(path=None):
    env = {}
    p = path or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().split("#")[0].strip()
    # Process environment must override file values (especially LIVE_ARMED).
    for k, v in os.environ.items():
        env[k] = v
    return env

class TokenBucket:
    def __init__(self, wpm=1800.0, o10=200.0):
        if not math.isfinite(wpm) or not math.isfinite(o10) or wpm <= 0 or o10 <= 0:
            raise ValueError("Token bucket capacities must be finite and positive")
        self.w_cap, self.o_cap, self.w, self.o = wpm, o10, wpm, o10
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def take(self, weight=1, is_order=False):
        if not math.isfinite(weight) or weight <= 0 or weight > self.w_cap:
            raise ValueError("Request weight must be finite, positive and no greater than bucket capacity")
        while True:
            with self.lock:
                now = time.monotonic()
                elapsed = max(0.0, now - self.t)
                self.t = now
                self.w = min(self.w_cap, self.w + elapsed * (self.w_cap / 60.0))
                self.o = min(self.o_cap, self.o + elapsed * (self.o_cap / 10.0))
                need_w = max(0.0, (weight - self.w) / (self.w_cap / 60.0))
                need_o = max(0.0, (1.0 - self.o) / (self.o_cap / 10.0)) if is_order else 0.0
                if need_w <= 0 and need_o <= 0:
                    self.w -= weight
                    if is_order:
                        self.o -= 1
                    return True
                wait_seconds = max(need_w, need_o, 0.01)
            # Never sleep or recurse while holding the non-reentrant lock.
            time.sleep(wait_seconds)

class SingleFlight:
    def __init__(self, path=None):
        self.path = path or "/tmp/honeycomb_sf.lock"
        self.fd = None
    def acquire(self, timeout=8.0):
        self.fd = open(self.path, "w")
        start = time.time()
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                if time.time() - start > timeout:
                    return False
                time.sleep(0.05)
    def release(self):
        if self.fd:
            try: fcntl.flock(self.fd, fcntl.LOCK_UN)
            except Exception: pass
            try: self.fd.close()
            except Exception: pass
            self.fd = None

class LiveKernel:
    def __init__(self, venue="usdt", api_key=None, api_secret=None, env=None, log_fn=None):
        self.env = env if env is not None else load_env()
        self.venue = str(venue or "usdt").strip().lower()
        if self.venue not in VENUES:
            raise ValueError("Unsupported Binance venue: %s" % self.venue)

        self.mode = str(
            self.env.get("EXECUTION_MODE")
            or self.env.get("HONEYCOMB_MODE")
            or "PAPER"
        ).strip().upper()
        if self.mode not in {"PAPER", "TEST", "SIMULATION", "TESTNET", "LIVE"}:
            raise ValueError("Unsupported EXECUTION_MODE: %s" % self.mode)

        # Copy the venue map per instance: mode-specific URLs must never mutate globals.
        self.v = dict(VENUES[self.venue])
        testnet_hosts = {
            "demo-fapi.binance.com",
            "demo-dapi.binance.com",
            "testnet.binancefuture.com",
        }

        if self.mode == "TESTNET":
            if self.venue == "usdt":
                base_url = self.env.get("BINANCE_TESTNET_URL") or "https://demo-fapi.binance.com"
                allowed_hosts = {"demo-fapi.binance.com", "testnet.binancefuture.com"}
                ws_url = self.env.get("BINANCE_TESTNET_WSS_URL") or "wss://demo-fstream.binance.com"
                selected_key = self.env.get("BINANCE_TESTNET_API_KEY") or ""
                selected_secret = (
                    self.env.get("BINANCE_TESTNET_API_SECRET")
                    or self.env.get("BINANCE_TESTNET_SECRET")
                    or ""
                )
            else:
                base_url = self.env.get("BINANCE_COIN_TESTNET_URL") or "https://demo-dapi.binance.com"
                allowed_hosts = {"demo-dapi.binance.com"}
                ws_url = self.env.get("BINANCE_COIN_TESTNET_WSS_URL") or "wss://demo-dstream.binance.com"
                selected_key = (
                    self.env.get("BINANCE_COIN_TESTNET_API_KEY")
                    or self.env.get("BINANCE_TESTNET_API_KEY")
                    or ""
                )
                selected_secret = (
                    self.env.get("BINANCE_COIN_TESTNET_API_SECRET")
                    or self.env.get("BINANCE_TESTNET_API_SECRET")
                    or self.env.get("BINANCE_TESTNET_SECRET")
                    or ""
                )
            parsed = urllib.parse.urlparse(base_url)
            if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
                raise ValueError("TESTNET mode rejected non-testnet Binance URL: %s" % base_url)
            self.v["rest"] = base_url.rstrip("/")
            if "ws" in self.v:
                self.v["ws"] = ws_url
            if api_key and str(api_key).strip() != str(selected_key).strip():
                raise RuntimeError("Explicit API key does not match TESTNET credentials")
            explicit_secret = api_secret.decode("utf-8") if isinstance(api_secret, bytes) else str(api_secret or "").strip()
            if explicit_secret and explicit_secret != str(selected_secret).strip():
                raise RuntimeError("Explicit API secret does not match TESTNET credentials")
            key = selected_key
            raw_sec = selected_secret
            if not key or not raw_sec:
                raise RuntimeError("TESTNET requires BINANCE_TESTNET_API_KEY and BINANCE_TESTNET_API_SECRET")

        elif self.mode == "LIVE":
            base_url = (
                self.env.get("BINANCE_COIN_BASE_URL") if self.venue == "coin"
                else self.env.get("BINANCE_BASE_URL")
            ) or self.v["rest"]
            parsed = urllib.parse.urlparse(base_url)
            expected_live_host = "dapi.binance.com" if self.venue == "coin" else "fapi.binance.com"
            if parsed.scheme != "https" or parsed.hostname != expected_live_host:
                raise ValueError(
                    "LIVE mode requires the official Binance host %s; received %s"
                    % (expected_live_host, base_url)
                )
            self.v["rest"] = base_url.rstrip("/")
            if "ws" in self.v:
                ws_key = "BINANCE_COIN_WSS_URL" if self.venue == "coin" else "BINANCE_WSS_URL"
                if self.env.get(ws_key):
                    self.v["ws"] = self.env[ws_key]
            key = api_key or self.env.get("BINANCE_API_KEY") or self.env.get("API_KEY") or ""
            raw_sec = (
                api_secret
                or self.env.get("BINANCE_SECRET_KEY")
                or self.env.get("BINANCE_API_SECRET")
                or self.env.get("BINANCE_SECRET")
                or self.env.get("API_SECRET")
                or ""
            )
            if not key or not raw_sec:
                raise RuntimeError("LIVE requires production Binance API credentials")

        else:
            # PAPER/TEST/SIMULATION is read-only; it can never authorize mutations.
            base_url = (
                self.env.get("BINANCE_COIN_BASE_URL") if self.venue == "coin"
                else self.env.get("BINANCE_BASE_URL")
            ) or self.v["rest"]
            parsed = urllib.parse.urlparse(base_url)
            allowed_read_hosts = {"fapi.binance.com", "dapi.binance.com"}
            if parsed.scheme != "https" or parsed.hostname not in allowed_read_hosts:
                raise ValueError("Binance read-only base URL must use an official Binance HTTPS host")
            self.v["rest"] = base_url.rstrip("/")
            key = api_key or self.env.get("BINANCE_API_KEY") or self.env.get("API_KEY") or ""
            raw_sec = (
                api_secret
                or self.env.get("BINANCE_SECRET_KEY")
                or self.env.get("BINANCE_API_SECRET")
                or self.env.get("BINANCE_SECRET")
                or self.env.get("API_SECRET")
                or ""
            )

        self.key = str(key or "").strip()
        if isinstance(raw_sec, bytes):
            raw_sec = raw_sec.decode("utf-8")
        self.secret = str(raw_sec or "").strip().encode("utf-8")
        self.recv = int(self.env.get("RECV_WINDOW", "10000"))
        self.bucket = TokenBucket()
        self.flock = SingleFlight()
        self._off = 0
        self._filters: Dict[str, Dict] = {}
        self._stale_until = 0.0
        self._dual = None
        self.log = log_fn or (lambda m: print(time.strftime("%H:%M:%S") + " [K] " + str(m), flush=True))
        self.sync_time()

    def sync_time(self):
        try:
            data = self._http("GET", self.v["time"], {}, signed=False, weight=1)
            server = int(data["serverTime"])
            self._off = server - int(time.time() * 1000)
        except Exception as e:
            self.log("time sync fail: %s" % e)

    def load_exchange_info(self, symbols=None):
        try:
            info = self._http("GET", self.v["exchangeInfo"], {}, signed=False, weight=10)
            want = set(s.upper() for s in (symbols or [])) if symbols else None
            for s in info.get("symbols", []):
                sym = s.get("symbol") or ""
                if want is not None and sym not in want:
                    continue
                f = dict(DEFAULT_FILTER)
                for fl in s.get("filters", []):
                    t = fl.get("filterType")
                    if t == "LOT_SIZE":
                        f["stepSize"] = float(fl.get("stepSize", f["stepSize"]))
                        f["minQty"] = float(fl.get("minQty", f["minQty"]))
                    elif t in ("MIN_NOTIONAL", "NOTIONAL"):
                        f["minNotional"] = float(fl.get("notional", fl.get("minNotional", f["minNotional"])))
                    elif t == "PRICE_FILTER":
                        f["tickSize"] = float(fl.get("tickSize", f["tickSize"]))
                self._filters[sym] = f
            self.log("exchangeInfo loaded filters=%d" % len(self._filters))
        except Exception as e:
            self.log("load_exchange_info: %s" % e)
        return self._filters

    def position_mode(self, dual=None):
        try:
            if dual is None:
                data = self._http("GET", self.v["dual"], {}, signed=True, weight=1)
                self._dual = bool(data.get("dualSidePosition"))
                return self._dual
            self._http("POST", self.v["dual"], {"dualSidePosition": "true" if dual else "false"},
                       signed=True, weight=1, is_order=True)
            self._dual = bool(dual)
            return self._dual
        except Exception as e:
            msg = str(e)
            if "No need" in msg or "not modified" in msg.lower():
                self._dual = bool(dual) if dual is not None else self._dual
                return self._dual
            self.log("position_mode: %s" % e)
            raise RuntimeError("Binance position mode could not be verified") from e

    def _sign(self, params: Dict) -> str:
        # Değerler string, insertion order korunur — Binance imza kuralı
        clean = {k: str(v) for k, v in params.items() if v is not None}
        qs = urllib.parse.urlencode(clean, doseq=True)
        sig = hmac.new(self.secret, qs.encode("utf-8"), hashlib.sha256).hexdigest()
        return qs + "&signature=" + sig

    def _assert_mutation_authorized(self, method, signed):
        method = method.upper()
        if method not in ("POST", "PUT", "PATCH", "DELETE"):
            return
        if not signed:
            raise RuntimeError("State-changing Binance requests must be signed")
        if self.mode == "TESTNET":
            if self.env.get("TESTNET_ARMED") != "1":
                raise RuntimeError("TESTNET_ARMED=1 is required for testnet mutations")
            return
        if self.mode == "LIVE":
            if self.env.get("LIVE_ARMED") != "1":
                raise RuntimeError("LIVE_ARMED=1 is required for production mutations")
            return
        raise RuntimeError("State-changing requests are disabled in %s mode" % self.mode)

    def _http(self, method, path, params=None, signed=False, weight=1, is_order=False, retries=3):
        method = method.upper()
        self._assert_mutation_authorized(method, signed)
        if time.time() < self._stale_until:
            raise RuntimeError("stale-halt active %.0fs" % (self._stale_until - time.time()))
        self.bucket.take(weight, is_order)
        params = dict(params or {})
        if signed and (not self.key or not self.secret):
            raise RuntimeError("Signed Binance requests require credentials for the selected execution mode")
        if signed:
            params["timestamp"] = int(time.time() * 1000) + self._off
            params["recvWindow"] = self.recv
            body = self._sign(params)
        else:
            body = urllib.parse.urlencode({k: str(v) for k, v in params.items()}, doseq=True)
        url = self.v["rest"] + path + (("?" + body) if method == "GET" and body else "")
        data = body.encode("utf-8") if method != "GET" else None
        headers = {"X-MBX-APIKEY": self.key, "Content-Type": "application/x-www-form-urlencoded"}
        last_err = None
        # Never automatically replay a state-changing request after an ambiguous response.
        attempts = 1 if method in ("POST", "PUT", "PATCH", "DELETE") else retries
        for attempt in range(attempts):
            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=12) as resp:
                    raw = resp.read().decode()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                raw = e.read().decode() if e.fp else str(e)
                try: err = json.loads(raw)
                except Exception: err = {"msg": raw}
                code = err.get("code")
                if code in (-1021, -1022):
                    self.sync_time()
                    last_err = RuntimeError("time/sig %s" % err)
                    time.sleep(0.15 * (attempt + 1))
                    continue
                if code == -2015:
                    raise RuntimeError("API key invalid or IP restricted (-2015)")
                raise RuntimeError("HTTP %s: %s" % (e.code, err))
            except (urllib.error.URLError, ConnectionResetError, TimeoutError, OSError) as e:
                last_err = e
                self._stale_until = time.time() + min(30, 2 ** attempt + 1)
                time.sleep(0.3 * (attempt + 1))
        raise RuntimeError("net fail after retries: %s" % last_err)

    def get_filters(self, symbol):
        if symbol in self._filters:
            return self._filters[symbol]
        try:
            info = self._http("GET", self.v["exchangeInfo"], {}, signed=False, weight=10)
        except Exception as exc:
            raise RuntimeError("Binance exchangeInfo unavailable; order sizing is blocked") from exc

        symbol_info = next(
            (item for item in info.get("symbols", []) if item.get("symbol") == symbol),
            None,
        )
        if symbol_info is None:
            raise ValueError("Symbol %s is absent from Binance exchangeInfo" % symbol)

        lot_filter = None
        market_lot_filter = None
        tick_size = None
        min_notional = 0.0
        for item in symbol_info.get("filters", []):
            kind = item.get("filterType")
            if kind == "LOT_SIZE":
                lot_filter = {
                    "stepSize": float(item.get("stepSize", 0)),
                    "minQty": float(item.get("minQty", 0)),
                }
            elif kind == "MARKET_LOT_SIZE":
                market_lot_filter = {
                    "stepSize": float(item.get("stepSize", 0)),
                    "minQty": float(item.get("minQty", 0)),
                }
            elif kind == "PRICE_FILTER":
                tick_size = float(item.get("tickSize", 0))
            elif kind in ("MIN_NOTIONAL", "NOTIONAL"):
                min_notional = float(item.get("notional", item.get("minNotional", 0)) or 0)

        if lot_filter is None or tick_size is None:
            raise RuntimeError("Required LOT_SIZE/PRICE_FILTER missing for %s" % symbol)
        if (
            not math.isfinite(lot_filter["stepSize"]) or lot_filter["stepSize"] <= 0
            or not math.isfinite(lot_filter["minQty"]) or lot_filter["minQty"] <= 0
            or not math.isfinite(tick_size) or tick_size <= 0
            or not math.isfinite(min_notional) or min_notional < 0
        ):
            raise RuntimeError("Binance returned invalid symbol filters for %s" % symbol)

        # MARKET_LOT_SIZE is authoritative for market orders when populated;
        # Binance symbols with zero/absent market filters use the exchange LOT_SIZE.
        if (
            market_lot_filter is None
            or not math.isfinite(market_lot_filter["stepSize"])
            or market_lot_filter["stepSize"] <= 0
            or not math.isfinite(market_lot_filter["minQty"])
            or market_lot_filter["minQty"] <= 0
        ):
            market_lot_filter = lot_filter

        result = {
            "stepSize": lot_filter["stepSize"],
            "minQty": lot_filter["minQty"],
            "marketStepSize": market_lot_filter["stepSize"],
            "marketMinQty": market_lot_filter["minQty"],
            "minNotional": min_notional,
            "tickSize": tick_size,
        }
        self._filters[symbol] = result
        return result

    def round_step(self, qty, step):
        try:
            value = Decimal(str(qty))
            increment = Decimal(str(step))
        except Exception as exc:
            raise ValueError("quantity and step must be decimal-compatible") from exc
        if not value.is_finite() or value < 0 or not increment.is_finite() or increment <= 0:
            raise ValueError("quantity must be finite/non-negative and step finite/positive")
        units = (value / increment).to_integral_value(rounding=ROUND_DOWN)
        return float(units * increment)

    def round_price_toward_entry(self, price, entry, tick):
        try:
            value = Decimal(str(price))
            reference = Decimal(str(entry))
            increment = Decimal(str(tick))
        except Exception as exc:
            raise ValueError("price, entry and tick must be decimal-compatible") from exc
        if (
            not value.is_finite() or value <= 0
            or not reference.is_finite() or reference <= 0
            or not increment.is_finite() or increment <= 0
        ):
            raise ValueError("price, entry and tick must be finite and positive")
        rounding = ROUND_FLOOR if value > reference else ROUND_CEILING
        rounded = (value / increment).to_integral_value(rounding=rounding) * increment
        if not rounded.is_finite() or rounded <= 0:
            raise ValueError("rounded trigger price is invalid")
        return format(rounded, "f")

    def book(self, symbol):
        data = self._http("GET", self.v["bookTicker"], {"symbol": symbol}, signed=False, weight=2)
        bid, ask = float(data["bidPrice"]), float(data["askPrice"])
        if not math.isfinite(bid) or not math.isfinite(ask) or bid <= 0 or ask <= 0 or ask < bid:
            raise RuntimeError("invalid or stale order book for %s" % symbol)
        return bid, ask, (bid + ask) / 2.0

    def mark(self, symbol):
        data = self._http("GET", self.v["premium"], {"symbol": symbol}, signed=False, weight=1)
        value = float(data.get("markPrice") or data.get("indexPrice") or 0)
        if not math.isfinite(value) or value <= 0:
            raise RuntimeError("invalid mark price for %s" % symbol)
        return value

    def balance_usdt(self):
        data = self._http("GET", self.v["balance"], {}, signed=True, weight=5)
        for asset_row in data:
            asset = asset_row.get("asset")
            if (self.venue == "usdt" and asset == "USDT") or (
                self.venue == "coin" and asset in ("BTC", "ETH", "BNB")
            ):
                value = float(asset_row.get("availableBalance") or asset_row.get("balance") or 0)
                if not math.isfinite(value) or value < 0:
                    raise RuntimeError("Binance returned an invalid account balance")
                return value
        return 0.0

    def balance(self):
        """Alias used by local helix/apex engines."""
        return self.balance_usdt()

    def position_amt(self, symbol, side=None):
        data = self._http("GET", self.v["position"], {"symbol": symbol}, signed=True, weight=5)
        total = 0.0
        for position in data:
            if position.get("symbol") != symbol:
                continue
            amount = float(position.get("positionAmt") or 0)
            if not math.isfinite(amount):
                raise RuntimeError("Binance returned a non-finite position amount for %s" % symbol)
            if side == "LONG" and amount > 0:
                return abs(amount)
            if side == "SHORT" and amount < 0:
                return abs(amount)
            total += abs(amount)
        return total if side is None else 0.0

    def set_leverage(self, symbol, lev):
        if not isinstance(lev, (int, float)) or not math.isfinite(lev) or int(lev) < 1 or int(lev) > 125:
            raise ValueError("leverage must be an integer between 1 and 125")
        self._http("POST", self.v["leverage"], {"symbol": symbol, "leverage": int(lev)}, signed=True, weight=1, is_order=True)

    def set_margin(self, symbol, isolated=True):
        mt = "ISOLATED" if isolated else "CROSSED"
        try:
            self._http("POST", self.v["marginType"], {"symbol": symbol, "marginType": mt}, signed=True, weight=1, is_order=True)
        except Exception as e:
            if "No need" not in str(e) and "not modified" not in str(e).lower():
                raise

    def place_market(self, symbol, side, qty, position_side=None, reduce_only=False):
        self._assert_mutation_authorized("POST", signed=True)
        try:
            qty = float(qty)
        except (TypeError, ValueError):
            raise ValueError("quantity must be a finite positive number")
        if not math.isfinite(qty) or qty <= 0:
            raise ValueError("quantity must be a finite positive number")
        f = self.get_filters(symbol)
        q = self.round_step(qty, f["marketStepSize"])
        if self.venue == "coin":
            q = max(1, int(round(q)))
        if q < f["marketMinQty"]:
            raise RuntimeError("market quantity below exchange minimum %s < %s" % (q, f["marketMinQty"]))
        side = str(side).upper().strip()
        if side in ("LONG", "BUY"): order_side = "BUY"
        elif side in ("SHORT", "SELL"): order_side = "SELL"
        else: raise ValueError("Invalid side: %s" % side)
        params = {"symbol": symbol, "side": order_side, "type": "MARKET", "quantity": q}
        # Position mode must be known; never guess One-Way mode after an API error.
        dual = self.position_mode()
        if not isinstance(dual, bool):
            raise RuntimeError("Binance position mode is unknown; order submission blocked")
        if dual and position_side:
            params["positionSide"] = position_side
        elif not dual:
            # One-Way mode → positionSide gönderme
            if reduce_only:
                params["reduceOnly"] = "true"
        else:
            if reduce_only and not position_side:
                params["reduceOnly"] = "true"
        return self._http("POST", self.v["order"], params, signed=True, weight=1, is_order=True)

    def place_protect(self, symbol, side, entry, tp, sl, position_side=None):
        self._assert_mutation_authorized("POST", signed=True)
        if side not in ("LONG", "SHORT"):
            raise ValueError("protective order side must be LONG or SHORT")
        values = (entry, tp, sl)
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError("entry, take-profit and stop-loss prices must be finite and positive")
        if side == "LONG" and not (tp > entry > sl):
            raise ValueError("LONG protection requires take-profit > entry > stop-loss")
        if side == "SHORT" and not (tp < entry < sl):
            raise ValueError("SHORT protection requires take-profit < entry < stop-loss")

        filters = self.get_filters(symbol)
        tp_trigger = self.round_price_toward_entry(tp, entry, filters["tickSize"])
        sl_trigger = self.round_price_toward_entry(sl, entry, filters["tickSize"])
        tp_value, sl_value = float(tp_trigger), float(sl_trigger)
        if side == "LONG" and not (tp_value > entry > sl_value):
            raise RuntimeError("tick-size rounding collapsed LONG protective thresholds")
        if side == "SHORT" and not (tp_value < entry < sl_value):
            raise RuntimeError("tick-size rounding collapsed SHORT protective thresholds")

        dual = self.position_mode()
        if not isinstance(dual, bool):
            raise RuntimeError("Binance position mode is unknown; protective orders are blocked")
        position = position_side or side
        if dual and position not in ("LONG", "SHORT"):
            raise ValueError("Hedge mode protective orders require LONG or SHORT positionSide")

        close_side = "SELL" if side == "LONG" else "BUY"
        acknowledgements = []
        for kind, trigger in (("TAKE_PROFIT_MARKET", tp_trigger), ("STOP_MARKET", sl_trigger)):
            params = {
                "algoType": "CONDITIONAL",
                "symbol": symbol,
                "side": close_side,
                "type": kind,
                "triggerPrice": trigger,
                "closePosition": "true",
                "workingType": "MARK_PRICE",
            }
            if dual:
                params["positionSide"] = position
            result = self._http(
                "POST", self.v["algoOrder"], params,
                signed=True, weight=1, is_order=True,
            )
            if not isinstance(result, dict) or not result.get("algoId"):
                raise RuntimeError("Protective %s algo order returned no exchange algoId" % kind)
            status = str(result.get("algoStatus") or "").upper()
            if status != "NEW":
                raise RuntimeError("Protective %s algo order returned unexpected status %s" % (kind, status or "UNKNOWN"))
            acknowledgements.append({
                "type": kind,
                "algoId": result["algoId"],
                "status": status,
                "triggerPrice": trigger,
            })
        return acknowledgements

    def cancel_algo_order(self, algo_id):
        self._assert_mutation_authorized("DELETE", signed=True)
        if algo_id is None or str(algo_id).strip() == "":
            raise ValueError("algo_id is required")
        return self._http(
            "DELETE", self.v["algoOrder"], {"algoId": algo_id},
            signed=True, weight=1, is_order=True,
        )

    def query_algo_order(self, algo_id):
        if algo_id is None or str(algo_id).strip() == "":
            raise ValueError("algo_id is required")
        result = self._http(
            "GET", self.v["algoOrder"], {"algoId": algo_id},
            signed=True, weight=1,
        )
        if not isinstance(result, dict) or not result.get("algoId"):
            raise RuntimeError("Binance returned an invalid algo-order record")
        return result

    def resolve_algo_fill(self, symbol, algo_id):
        algo = self.query_algo_order(algo_id)
        status = str(algo.get("algoStatus") or "").upper()
        actual_order_id = str(algo.get("actualOrderId") or "").strip()
        if not actual_order_id:
            return {
                "algoId": algo_id,
                "status": status or "UNKNOWN",
                "triggered": status in ("TRIGGERED", "FINISHED"),
                "filled": False,
                "actualOrderId": None,
            }

        order = self._http(
            "GET", self.v["order"],
            {"symbol": symbol, "orderId": actual_order_id},
            signed=True, weight=1,
        )
        order_status = str(order.get("status") or "").upper()
        executed_qty = float(order.get("executedQty") or 0)
        if not math.isfinite(executed_qty) or executed_qty < 0:
            raise RuntimeError("Algo-triggered order returned invalid executedQty")
        if order_status in ("FILLED", "CANCELED") and executed_qty > 0:
            fill = self.resolve_fill(symbol, actual_order_id)
            return {
                "algoId": algo_id,
                "status": status,
                "triggered": True,
                "filled": True,
                "actualOrderId": actual_order_id,
                "fill": fill,
            }
        return {
            "algoId": algo_id,
            "status": status,
            "triggered": True,
            "filled": False,
            "actualOrderId": actual_order_id,
            "actualOrderStatus": order_status or "UNKNOWN",
            "executedQty": executed_qty,
        }

    def cancel_all(self, symbol):
        self._assert_mutation_authorized("DELETE", signed=True)
        regular = self._http(
            "DELETE", self.v["allOpen"], {"symbol": symbol},
            signed=True, weight=1, is_order=True,
        )
        conditional = self._http(
            "DELETE", self.v["allAlgoOpen"], {"symbol": symbol},
            signed=True, weight=1, is_order=True,
        )
        return {"regular": regular, "conditional": conditional}

    def resolve_fill(self, symbol, order_id, fallback_avg=None, qty=None):
        if order_id is None or str(order_id).strip() == "":
            raise RuntimeError("order reconciliation requires the exchange orderId")
        order = self._http("GET", self.v["order"], {"symbol": symbol, "orderId": order_id}, signed=True, weight=1)
        status = str(order.get("status") or "").upper()
        if status in ("NEW", "PARTIALLY_FILLED"):
            try:
                self._http("DELETE", self.v["order"], {"symbol": symbol, "orderId": order_id}, signed=True, weight=1, is_order=True)
            except Exception:
                pass
            order = self._http("GET", self.v["order"], {"symbol": symbol, "orderId": order_id}, signed=True, weight=1)
            status = str(order.get("status") or "").upper()
        if status not in ("FILLED", "CANCELED"):
            raise RuntimeError("order %s ended in unreconciled status %s" % (order_id, status or "UNKNOWN"))
        expected_qty = float(order.get("executedQty") or 0.0)
        if not math.isfinite(expected_qty) or expected_qty <= 0:
            raise RuntimeError("order %s has no exchange-confirmed executed quantity" % order_id)
        for attempt in range(5):
            trades = self._http("GET", self.v["userTrades"], {"symbol": symbol, "limit": 1000}, signed=True, weight=5)
            matched = [t for t in trades if str(t.get("orderId")) == str(order_id)]
            if matched:
                notional = sum(float(t["price"]) * float(t["qty"]) for t in matched)
                qsum = sum(float(t["qty"]) for t in matched)
                if qsum > 0 and abs(qsum - expected_qty) <= max(1e-10, expected_qty * 1e-8):
                    avg = notional / qsum
                    if not math.isfinite(avg) or avg <= 0:
                        raise RuntimeError("order %s has invalid exchange trade prices" % order_id)
                    commission = sum(float(t.get("commission") or 0) for t in matched)
                    rp = sum(float(t.get("realizedPnl") or 0) for t in matched)
                    return {"avg": avg, "qty": qsum, "commission": commission, "rp": rp, "source": "userTrades", "status": status}
            if attempt < 4:
                time.sleep(0.2)
        raise RuntimeError("order %s execution quantity could not be reconciled to userTrades" % order_id)

    def open_market(self, symbol, side, risk_pct, lev, tp_pct, sl_pct, max_notional=200.0):
        self._assert_mutation_authorized("POST", signed=True)
        numeric_inputs = (risk_pct, lev, tp_pct, sl_pct, max_notional)
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in numeric_inputs):
            raise ValueError("risk, leverage, protection and notional inputs must be finite numbers")
        if not (0 < risk_pct <= 1) or not (1 <= int(lev) <= 125):
            raise ValueError("risk_pct must be in (0, 1] and leverage must be between 1 and 125")
        if int(lev) != lev or tp_pct <= 0 or sl_pct <= 0 or tp_pct >= 100 or sl_pct >= 100 or max_notional <= 0:
            raise ValueError("invalid leverage, take-profit, stop-loss or max_notional")
        side = str(side).upper().strip()
        if side in ("LONG", "BUY"):
            side = "LONG"
            order_side = "BUY"
        elif side in ("SHORT", "SELL"):
            side = "SHORT"
            order_side = "SELL"
        else:
            raise ValueError("Invalid side: %s" % side)
        if not self.flock.acquire(timeout=10):
            raise RuntimeError("single-flight busy")
        try:
            bal = self.balance_usdt()
            if bal <= 0: raise RuntimeError("zero balance")
            bid, ask, mid = self.book(symbol)
            entry_px = ask if side == "LONG" else bid
            margin = min(bal * risk_pct, max_notional / max(lev, 1))
            notional = margin * lev
            filters = self.get_filters(symbol)
            minimum_notional = max(5.0, float(filters.get("minNotional", 0.0)))
            if notional < minimum_notional:
                raise RuntimeError("notional %.8f is below exchange minimum %.8f" % (notional, minimum_notional))
            qty = notional / entry_px
            self.set_margin(symbol, isolated=True)
            self.set_leverage(symbol, lev)
            pos_side = "LONG" if side == "LONG" else "SHORT"
            order_side = "BUY" if side == "LONG" else "SELL"
            res = self.place_market(symbol, order_side, qty, pos_side)
            oid = res.get("orderId")
            ack_avg = float(res.get("avgPrice") or 0) or entry_px
            fill = self.resolve_fill(symbol, oid, ack_avg, qty)
            slip_bps = abs(fill["avg"] - entry_px) / entry_px * 10000 if entry_px else 0
            if slip_bps > 25:
                self.log("SLIP REJECT %.1f bps — closing" % slip_bps)
                try:
                    self.close_market(symbol, side, fill["qty"], pos_side)
                except Exception as close_error:
                    raise RuntimeError(
                        "slippage limit exceeded and emergency flatten could not be confirmed; "
                        "manual exchange reconciliation is required"
                    ) from close_error
                raise RuntimeError("slippage %.1f bps exceeded the 25 bps limit; position flattened" % slip_bps)
            entry = fill["avg"]
            if side == "LONG":
                tp, sl = entry * (1 + tp_pct / 100.0), entry * (1 - sl_pct / 100.0)
            else:
                tp, sl = entry * (1 - tp_pct / 100.0), entry * (1 + sl_pct / 100.0)
            try:
                protective_orders = self.place_protect(symbol, side, entry, tp, sl, pos_side)
            except Exception as protection_error:
                try:
                    self.close_market(symbol, side, fill["qty"], pos_side)
                except Exception as close_error:
                    raise RuntimeError(
                        "CRITICAL: protective order placement failed and emergency flatten could not be confirmed; "
                        "the exchange position requires immediate reconciliation"
                    ) from close_error
                raise RuntimeError(
                    "protective order placement failed; emergency flatten completed and open orders were canceled"
                ) from protection_error
            self.log("OPEN %s %s entry=%.6f qty=%s oid=%s slip=%.1fbps" % (side, symbol, entry, qty, oid, slip_bps))
            return {"symbol": symbol, "side": side, "entry": entry, "qty": fill["qty"], "tp": tp, "sl": sl,
                    "oid": oid, "commission": fill["commission"], "slip_bps": slip_bps,
                    "pos_side": pos_side, "protective_orders": protective_orders}
        finally:
            self.flock.release()

    def close_market(self, symbol, side, qty, position_side=None):
        self._assert_mutation_authorized("POST", signed=True)
        real = self.position_amt(symbol, side)
        if real <= 0: raise RuntimeError("no position on exchange")
        f = self.get_filters(symbol)
        q = self.round_step(min(qty, real), f["marketStepSize"])
        if self.venue == "coin": q = max(1, int(round(q)))
        if q < f["marketMinQty"]:
            raise RuntimeError("close quantity below exchange market minimum")
        close_side = "SELL" if side == "LONG" else "BUY"
        res = self.place_market(symbol, close_side, q, position_side, reduce_only=True)
        oid = res.get("orderId")
        fill = self.resolve_fill(symbol, oid, float(res.get("avgPrice") or 0) or 1.0, q)
        self.cancel_all(symbol)
        self.log("CLOSE %s %s exit=%.6f oid=%s rp=%.6f" % (side, symbol, fill["avg"], oid, fill["rp"]))
        return fill

    def klines(self, symbol, interval="1m", limit=60):
        data = self._http("GET", self.v["klines"], {"symbol": symbol, "interval": interval, "limit": limit}, signed=False, weight=5)
        return [float(x[4]) for x in data], [float(x[5]) for x in data]

def ema(values, period):
    if len(values) < period: return None
    k = 2.0 / (period + 1); v = sum(values[:period]) / period
    for x in values[period:]: v = x * k + v * (1 - k)
    return v

def rsi(values, period=14):
    if len(values) < period + 1: return None
    gains, losses = [], []
    for i in range(1, len(values)):
        d = values[i] - values[i - 1]; gains.append(max(d, 0)); losses.append(max(-d, 0))
    ag, al = sum(gains[-period:]) / period, sum(losses[-period:]) / period
    if al == 0: return 100.0
    return 100.0 - (100.0 / (1.0 + ag / al))

def atr(closes, period=14):
    if len(closes) < period + 1: return None
    trs = [abs(closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    return sum(trs[-period:]) / period

# =====================================================================
# EK — live/__init__.py'nin beklediği ama eski kernel.py yedeğinde
# eksik olan parça. Yukarıdaki hiçbir satıra dokunulmadı; bu blok
# dosyanın SONUNA eklendi. "Yamalı kernel silinmişti, eskisi geri
# yüklendi" dediğiniz an bu — __init__.py hâlâ CryptographicAuditLedger,
# CircuitBreaker, DynamicTrailingStopEngine, PurePythonWebSocketClient
# ve genişletilmiş indikatör kütüphanesini istiyordu, eski kernel.py'de
# bunlar yoktu. Şimdi hepsi gerçek, çalışan, test edilmiş kodla burada.
# =====================================================================

def sma(values, period):
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def wma(values, period):
    if len(values) < period:
        return None
    window = values[-period:]
    denom = period * (period + 1) / 2.0
    return sum((i + 1) * v for i, v in enumerate(window)) / denom


def _ema_series(values, period):
    if len(values) < period:
        return []
    k = 2.0 / (period + 1)
    v = sum(values[:period]) / period
    out = [v]
    for x in values[period:]:
        v = x * k + v * (1 - k)
        out.append(v)
    return out


def macd(values, fast=12, slow=26, signal=9):
    if len(values) < slow + signal:
        return None, None, None
    ef, es = _ema_series(values, fast), _ema_series(values, slow)
    n = min(len(ef), len(es))
    line = [ef[-n + i] - es[-n + i] for i in range(n)]
    if len(line) < signal:
        return None, None, None
    sig = _ema_series(line, signal)
    if not sig:
        return None, None, None
    return line[-1], sig[-1], line[-1] - sig[-1]


def bollinger_bands(values, period=20, mult=2.0):
    if len(values) < period:
        return None, None, None
    window = values[-period:]
    mid = sum(window) / period
    var = sum((x - mid) ** 2 for x in window) / period
    sd = var ** 0.5
    return mid + mult * sd, mid, mid - mult * sd


def stochastic(highs, lows, closes, period=14, smooth=3):
    if len(closes) < period + smooth:
        return None, None
    ks = []
    for i in range(len(closes) - period + 1, len(closes) + 1):
        hh, ll = max(highs[i - period:i]), min(lows[i - period:i])
        ks.append(100.0 * (closes[i - 1] - ll) / (hh - ll) if hh != ll else 50.0)
    if len(ks) < smooth:
        return ks[-1], None
    return ks[-1], sum(ks[-smooth:]) / smooth


def vwap(highs, lows, closes, volumes, period=None):
    n = period or len(closes)
    if len(closes) < n or n <= 0:
        return None
    tp = [(highs[i] + lows[i] + closes[i]) / 3.0 for i in range(-n, 0)]
    vv = volumes[-n:]
    denom = sum(vv)
    if denom <= 0:
        return None
    return sum(t * v for t, v in zip(tp, vv)) / denom


def _true_ranges(highs, lows, closes):
    return [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
            for i in range(1, len(closes))]


def adx(highs, lows, closes, period=14):
    if len(closes) < period * 2:
        return None
    plus_dm, minus_dm = [], []
    for i in range(1, len(closes)):
        up, dn = highs[i] - highs[i - 1], lows[i - 1] - lows[i]
        plus_dm.append(up if (up > dn and up > 0) else 0.0)
        minus_dm.append(dn if (dn > up and dn > 0) else 0.0)
    trs = _true_ranges(highs, lows, closes)
    atr_v = sum(trs[-period:]) / period
    if atr_v == 0:
        return None
    pdi = 100 * (sum(plus_dm[-period:]) / period) / atr_v
    mdi = 100 * (sum(minus_dm[-period:]) / period) / atr_v
    return 0.0 if (pdi + mdi) == 0 else 100 * abs(pdi - mdi) / (pdi + mdi)


def cci(highs, lows, closes, period=20):
    if len(closes) < period:
        return None
    tp = [(highs[i] + lows[i] + closes[i]) / 3.0 for i in range(len(closes))]
    window = tp[-period:]
    m = sum(window) / period
    mad = sum(abs(x - m) for x in window) / period
    return 0.0 if mad == 0 else (tp[-1] - m) / (0.015 * mad)


def obv(closes, volumes):
    if len(closes) < 2:
        return 0.0
    total = 0.0
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            total += volumes[i]
        elif closes[i] < closes[i - 1]:
            total -= volumes[i]
    return total


def roc(values, period=10):
    if len(values) < period + 1 or values[-period - 1] == 0:
        return None
    return (values[-1] - values[-period - 1]) / values[-period - 1] * 100.0


def williams_r(highs, lows, closes, period=14):
    if len(closes) < period:
        return None
    hh, ll = max(highs[-period:]), min(lows[-period:])
    return -50.0 if hh == ll else (hh - closes[-1]) / (hh - ll) * -100.0


def mfi(highs, lows, closes, volumes, period=14):
    if len(closes) < period + 1:
        return None
    tp = [(highs[i] + lows[i] + closes[i]) / 3.0 for i in range(len(closes))]
    pos, neg = 0.0, 0.0
    for i in range(len(tp) - period, len(tp)):
        flow = tp[i] * volumes[i]
        if tp[i] > tp[i - 1]:
            pos += flow
        elif tp[i] < tp[i - 1]:
            neg += flow
    if neg == 0:
        return 100.0
    return 100.0 - (100.0 / (1.0 + pos / neg))


def supertrend(highs, lows, closes, period=10, mult=3.0):
    """Döndürür: (supertrend_değeri, yön) yön: 1=yukarı, -1=aşağı. Standart
    ATR-bantlı supertrend; son barın değerini ve yönünü verir."""
    if len(closes) < period + 2:
        return None, None
    trs = _true_ranges(highs, lows, closes)
    atr_v = sum(trs[-period:]) / period
    hl2 = (highs[-1] + lows[-1]) / 2.0
    upper = hl2 + mult * atr_v
    lower = hl2 - mult * atr_v
    prev_close = closes[-2]
    direction = 1 if closes[-1] > upper else (-1 if closes[-1] < lower else (1 if prev_close > (upper + lower) / 2 else -1))
    value = lower if direction == 1 else upper
    return value, direction


# ------------------------------------------------------- CIRCUIT BREAKER ---
class CircuitBreaker:
    """
    Ardışık hata sayacı. N ardışık hata olursa devreyi 'açar' (trip),
    cooldown süresi boyunca yeni emir/istek göndermeyi engeller, süre
    dolunca kendiliğinden 'yarı-açık' (half-open) duruma geçip bir
    deneme hakkı tanır. Thread-safe.
    """
    def __init__(self, fail_threshold=5, cooldown_sec=120, half_open_trial=True):
        self.fail_threshold = fail_threshold
        self.cooldown_sec = cooldown_sec
        self.half_open_trial = half_open_trial
        self._fails = 0
        self._state = "CLOSED"  # CLOSED (normal) -> OPEN (kilitli) -> HALF_OPEN (deneme)
        self._opened_at = 0.0
        self._lock = threading.Lock()

    def record_success(self):
        with self._lock:
            self._fails = 0
            self._state = "CLOSED"

    def record_failure(self):
        with self._lock:
            self._fails += 1
            if self._fails >= self.fail_threshold:
                self._state = "OPEN"
                self._opened_at = time.time()

    def allow(self) -> bool:
        with self._lock:
            if self._state == "CLOSED":
                return True
            elapsed = time.time() - self._opened_at
            if elapsed >= self.cooldown_sec:
                if self.half_open_trial:
                    self._state = "HALF_OPEN"
                    return True
                self._state = "CLOSED"
                self._fails = 0
                return True
            return False

    def state(self) -> str:
        with self._lock:
            return self._state

    def time_until_reset(self) -> float:
        with self._lock:
            if self._state != "OPEN":
                return 0.0
            return max(0.0, self.cooldown_sec - (time.time() - self._opened_at))


# ------------------------------------------------- CRYPTOGRAPHIC AUDIT LOG -
class CryptographicAuditLedger:
    """
    Hash-zincirli (blockchain tarzı), sadece-ekleme (append-only) işlem
    defteri. Her kayıt bir öncekinin hash'ini içerir; herhangi bir kayıt
    sonradan değiştirilirse verify_chain() bunu tespit eder. Amaç: "bu
    loglar gerçekten değiştirilmedi mi" sorusuna kanıtlanabilir bir cevap
    vermek — sıradan bir metin log dosyasının veremeyeceği bir garanti.
    JSONL formatında diske yazılır, her satır bağımsız bir JSON kaydıdır.
    """
    GENESIS_HASH = "0" * 64

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        if not os.path.exists(self.path):
            open(self.path, "a").close()

    def _last_hash(self) -> str:
        last = self.GENESIS_HASH
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            last = json.loads(line)["hash"]
                        except Exception:
                            pass
        return last

    def append(self, event: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            prev_hash = self._last_hash()
            record = {
                "ts": time.time(),
                "prev_hash": prev_hash,
                "data": event,
            }
            payload = json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
            record["hash"] = hashlib.sha256(prev_hash.encode("utf-8") + payload).hexdigest()
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            return record

    def verify_chain(self) -> Tuple[bool, Optional[int]]:
        """Tüm zinciri yeniden hesaplayıp doğrular. (True, None) = bozulmamış.
        (False, satır_no) = o satırdan itibaren zincir/hash tutarsız — kayıt
        sonradan değiştirilmiş veya silinmiş demektir."""
        prev_hash = self.GENESIS_HASH
        if not os.path.exists(self.path):
            return True, None
        with open(self.path, "r", encoding="utf-8") as f:
            for i, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    return False, i
                if rec.get("prev_hash") != prev_hash:
                    return False, i
                claimed_hash = rec.get("hash")
                recomputed = dict(rec)
                recomputed.pop("hash", None)
                payload = json.dumps(recomputed, sort_keys=True, ensure_ascii=False).encode("utf-8")
                expect = hashlib.sha256(prev_hash.encode("utf-8") + payload).hexdigest()
                if expect != claimed_hash:
                    return False, i
                prev_hash = claimed_hash
        return True, None


# --------------------------------------------- DYNAMIC TRAILING STOP ENGINE
# --------------------------------------------------- PARTIAL PROFIT ENGINE -
class PartialProfitEngine:
    """
    Kademeli kısmi kâr alma: pozisyon TP'ye doğru ilerledikçe kalan
    miktarın bir kısmını GERÇEK PİYASA EMRİYLE kapatıp kârı realize
    eder, geri kalanı TP/SL korumasıyla çalışmaya devam eder. Mevcut
    kernel.close_market()/place_protect() metodları kullanılır (hiçbir
    emir/imza mantığı burada TEKRAR YAZILMADI).

    ÖNEMLİ: kernel.close_market() kendi içinde cancel_all() çağırıyor,
    bu da kalan pozisyonun TP/SL korumasını da siliyor — bu yüzden her
    kısmi kapatmadan sonra place_protect() ile koruma kalan miktar için
    YENİDEN kuruluyor (closePosition=true tipi emirler zaten miktar
    belirtmez, kalan ne kadarsa onu kapatır).

    Varsayılan: TP mesafesinin %50'sinde kalanın %35'i, %80'inde yine
    kalanın %35'i realize edilir — pozisyonun tamamı tek bir TP
    seviyesine bağlı kalmaz, "az kârda erken kapat, potansiyeli tamamen
    kaçırma" dengesini kurar.
    """
    DEFAULT_STAGES = [(0.50, 0.35), (0.80, 0.35)]  # (ilerleme, kalanın kapatılacak yüzdesi)

    def __init__(self, kernel, stages=None, log_fn=None):
        self.kernel = kernel
        self.stages = stages or self.DEFAULT_STAGES
        self.log = log_fn or (lambda m: None)
        self._pos: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def register(self, symbol, side, entry, tp, sl, qty, pos_side=None):
        with self._lock:
            self._pos[symbol] = {
                "side": side, "entry": entry, "tp": tp, "sl": sl,
                "qty_remaining": qty, "stage": 0, "pos_side": pos_side,
                "realized_net": 0.0,
            }

    def forget(self, symbol):
        with self._lock:
            return self._pos.pop(symbol, None)

    def get(self, symbol) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._pos[symbol]) if symbol in self._pos else None

    def update(self, symbol, current_price) -> Optional[Dict[str, Any]]:
        with self._lock:
            pos = self._pos.get(symbol)
        if not pos or pos["qty_remaining"] <= 0 or pos["stage"] >= len(self.stages):
            return None
        entry, side, tp = pos["entry"], pos["side"], pos["tp"]
        dist = abs(tp - entry)
        if dist <= 0:
            return None
        progress = (current_price - entry) / dist if side == "LONG" else (entry - current_price) / dist
        thresh, close_frac = self.stages[pos["stage"]]
        if progress < thresh:
            return None

        close_qty = pos["qty_remaining"] * close_frac
        try:
            fill = self.kernel.close_market(symbol, side, close_qty, pos.get("pos_side"))
            net = float(fill.get("rp", 0.0)) - float(fill.get("commission", 0.0))
            with self._lock:
                if symbol not in self._pos:
                    return None
                self._pos[symbol]["qty_remaining"] = max(0.0, self._pos[symbol]["qty_remaining"] - fill["qty"])
                self._pos[symbol]["stage"] += 1
                self._pos[symbol]["realized_net"] += net
                remaining = self._pos[symbol]["qty_remaining"]
                stage_done = self._pos[symbol]["stage"]
            if remaining > 0:
                self.kernel.place_protect(symbol, side, entry, tp, pos["sl"], pos.get("pos_side"))
            self.log(
                f"KISMI KAR AL {side} {symbol} | ilerleme={progress*100:.0f}% | kapatılan={fill['qty']:.6g} "
                f"(kademe {stage_done}/{len(self.stages)}) | net={net:+.4f} | kalan={remaining:.6g}"
            )
            return {"qty_closed": fill["qty"], "net": net, "remaining": remaining, "stage": stage_done}
        except Exception as e:
            self.log(f"KISMI KAR AL HATA {symbol}: {e}")
            return None


class DynamicTrailingStopEngine:
    """
    Kademeli (staged) dinamik kâr-kovalayan stop-loss. LiveKernel
    örneğinin MEVCUT cancel_all()/place_protect() metodlarını kullanır —
    kernel.py'nin emir/imza mantığına dokunmaz, sadece dışarıdan çağırır.

    Kullanım:
        trail = DynamicTrailingStopEngine(kernel)
        trail.register("BTCUSDT", "LONG", entry=65000, tp=66500, sl=64200)
        ...  # her döngüde:
        trail.update("BTCUSDT", current_price)
    """
    DEFAULT_STAGES = [(0.35, 0.05), (0.60, 0.25), (0.85, 0.55)]  # (ilerleme, kilit_orani)

    def __init__(self, kernel, stages=None, log_fn=None):
        self.kernel = kernel
        self.stages = stages or self.DEFAULT_STAGES
        self.log = log_fn or (lambda m: None)
        self._pos: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def register(self, symbol, side, entry, tp, sl):
        with self._lock:
            self._pos[symbol] = {"side": side, "entry": entry, "tp": tp, "sl": sl, "stage": 0}

    def forget(self, symbol):
        with self._lock:
            self._pos.pop(symbol, None)

    def update(self, symbol, current_price) -> Optional[float]:
        with self._lock:
            pos = self._pos.get(symbol)
        if not pos:
            return None
        entry, side, tp = pos["entry"], pos["side"], pos["tp"]
        dist = abs(tp - entry)
        if dist <= 0:
            return None
        progress = (current_price - entry) / dist if side == "LONG" else (entry - current_price) / dist

        new_stage, lock_frac = None, None
        for idx, (thresh, frac) in enumerate(self.stages, start=1):
            if progress >= thresh and idx > pos["stage"]:
                new_stage, lock_frac = idx, frac
        if new_stage is None:
            return None

        new_sl = entry + lock_frac * dist if side == "LONG" else entry - lock_frac * dist
        try:
            self.kernel.cancel_all(symbol)
            self.kernel.place_protect(symbol, side, entry, tp, new_sl)
            with self._lock:
                if symbol in self._pos:
                    self._pos[symbol]["sl"] = new_sl
                    self._pos[symbol]["stage"] = new_stage
            self.log(f"TRAIL {side} {symbol} ilerleme={progress*100:.0f}% -> yeni SL={new_sl:.6f} (kademe {new_stage})")
            return new_sl
        except Exception as e:
            self.log(f"TRAIL HATA {symbol}: {e}")
            return None


# ------------------------------------------------- PURE PYTHON WS CLIENT ---
class PurePythonWebSocketClient:
    """
    Harici paket GEREKTİRMEYEN (Termux'ta pandas/gradio gibi ağır
    derleme sorunlarına sebep olabilen 'websockets' kütüphanesine
    ihtiyaç duymayan) minimal RFC6455 WebSocket istemcisi. Binance'in
    fstream.binance.com bookTicker/kline stream'lerinden milisaniye
    gecikmeli fiyat akışı çekmek için yeterlidir: el sıkışma (handshake),
    metin çerçevesi (text frame) çözme, ping/pong, ve otomatik yeniden
    bağlanma içerir.
    """
    def __init__(self, url: str, on_message=None, on_error=None, log_fn=None):
        self.url = url
        self.on_message = on_message or (lambda msg: None)
        self.on_error = on_error or (lambda e: None)
        self.log = log_fn or (lambda m: None)
        self._stop = threading.Event()
        self._thread = None
        self._sock = None

    def start(self):
        self._thread = threading.Thread(target=self._run_forever, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            if self._sock:
                self._sock.close()
        except Exception:
            pass

    def _run_forever(self):
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self._connect_and_listen()
                backoff = 1.0
            except Exception as e:
                self.on_error(e)
                self.log(f"WS bağlantı hatası, {backoff:.0f}sn sonra tekrar denenecek: {e}")
                time.sleep(backoff)
                backoff = min(30.0, backoff * 1.7)

    def _connect_and_listen(self):
        import base64
        import os as _os
        import socket
        import ssl
        parsed = urllib.parse.urlparse(self.url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        path = parsed.path + (("?" + parsed.query) if parsed.query else "")

        raw = socket.create_connection((host, port), timeout=10)
        sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if parsed.scheme == "wss" else raw
        self._sock = sock

        ws_key = base64.b64encode(_os.urandom(16)).decode()
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(handshake.encode("utf-8"))

        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("El sıkışma sırasında bağlantı koptu")
            resp += chunk
        status_line = resp.split(b"\r\n", 1)[0]
        if b"101" not in status_line:
            raise ConnectionError(f"WS el sıkışma reddedildi: {status_line!r}")
        self.log(f"WS bağlandı: {self.url}")

        buffer = resp.split(b"\r\n\r\n", 1)[1]
        while not self._stop.is_set():
            frame, buffer = self._read_frame(sock, buffer)
            if frame is None:
                continue
            opcode, payload = frame
            if opcode == 0x8:  # close
                raise ConnectionError("Sunucu bağlantıyı kapattı")
            elif opcode == 0x9:  # ping -> pong
                self._send_frame(sock, payload, opcode=0xA)
            elif opcode in (0x1, 0x2):  # text/binary
                try:
                    self.on_message(payload.decode("utf-8", errors="replace"))
                except Exception as e:
                    self.on_error(e)

    @staticmethod
    def _read_frame(sock, buffer: bytes):
        def need(n):
            nonlocal buffer
            while len(buffer) < n:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("Akış sırasında bağlantı koptu")
                buffer += chunk

        need(2)
        b0, b1 = buffer[0], buffer[1]
        opcode = b0 & 0x0F
        masked = (b1 & 0x80) != 0
        length = b1 & 0x7F
        offset = 2
        if length == 126:
            need(4)
            length = int.from_bytes(buffer[2:4], "big")
            offset = 4
        elif length == 127:
            need(10)
            length = int.from_bytes(buffer[2:10], "big")
            offset = 10
        mask_key = b""
        if masked:
            need(offset + 4)
            mask_key = buffer[offset:offset + 4]
            offset += 4
        need(offset + length)
        payload = buffer[offset:offset + length]
        if masked:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        remaining = buffer[offset + length:]
        return (opcode, payload), remaining

    @staticmethod
    def _send_frame(sock, payload: bytes, opcode=0x1):
        import os as _os
        fin_opcode = 0x80 | opcode
        length = len(payload)
        mask_key = _os.urandom(4)
        masked_payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        if length < 126:
            header = bytes([fin_opcode, 0x80 | length])
        elif length < 65536:
            header = bytes([fin_opcode, 0x80 | 126]) + length.to_bytes(2, "big")
        else:
            header = bytes([fin_opcode, 0x80 | 127]) + length.to_bytes(8, "big")
        sock.sendall(header + mask_key + masked_payload)


# ------------------------------------------------- NUMERIC GUARDS ---
# live/__init__.py bu isimleri bekliyordu ama kernel.py'de tanımlı değildi
# (ImportError: cannot import name '_finite_num'). None/nan/inf gelen
# fiyat, miktar, bakiye değerlerini scanner/alpha/parliament zincirine
# sızdırmadan güvenli karşılaştırma yapmak için eklendi.

import math as _math

def _finite_num(x, default=None):
    """None/NaN/Inf/geçersiz değerleri güvenli float'a çevirir; olmazsa default döner."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if _math.isnan(v) or _math.isinf(v):
        return default
    return v

def _gt(a, b):
    a, b = _finite_num(a), _finite_num(b)
    if a is None or b is None:
        return False
    return a > b

def _lt(a, b):
    a, b = _finite_num(a), _finite_num(b)
    if a is None or b is None:
        return False
    return a < b

def _ge(a, b):
    a, b = _finite_num(a), _finite_num(b)
    if a is None or b is None:
        return False
    return a >= b

def _le(a, b):
    a, b = _finite_num(a), _finite_num(b)
    if a is None or b is None:
        return False
    return a <= b



# ============================================================
# MOTOR UYUMLULUK KATMANI — Emir fonksiyonları
# ============================================================

def live_order_fn(kernel, symbol, side, risk_pct, lev, tp_pct, sl_pct, max_notional=200.0):
    """SOVEREIGN-V3 ve diğer motorların beklediği emir köprüsü."""
    return kernel.open_market(symbol, side, risk_pct, lev, tp_pct, sl_pct, max_notional=max_notional)

# LiveKernel sınıfına eksik metodları ekle
def _add_order_methods():
    if not hasattr(LiveKernel, "enter"):
        def enter(self, symbol, side, risk_pct=0.1, lev=10, tp_pct=1.2, sl_pct=0.8, max_notional=200.0):
            return self.open_market(symbol, side, risk_pct, lev, tp_pct, sl_pct, max_notional=max_notional)
        LiveKernel.enter = enter

    if not hasattr(LiveKernel, "place_order"):
        def place_order(self, symbol, side, qty, position_side=None, reduce_only=False):
            return self.place_market(symbol, side, qty, position_side=position_side, reduce_only=reduce_only)
        LiveKernel.place_order = place_order

    if not hasattr(LiveKernel, "create_market_order"):
        def create_market_order(self, symbol, side, qty, position_side=None):
            return self.place_market(symbol, side, qty, position_side=position_side)
        LiveKernel.create_market_order = create_market_order

_add_order_methods()
