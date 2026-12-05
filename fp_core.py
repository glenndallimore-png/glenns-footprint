"""fp_core.py - live footprint store from Binance USDT-perp aggTrades (crypto only).
A kline can't show within-bar bid/ask; aggTrades can: each trade has price, qty,
and m=isBuyerMaker. m=True -> sell-initiated (hit BID). m=False -> buy-initiated (hit ASK).
Bounded pagination only. Run with the bot venv python (httpx + truststore present).
"""
import os, time, threading, math
import certifi
os.environ.setdefault("CURL_CA_BUNDLE", certifi.where())
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
import truststore; truststore.inject_into_ssl()
import httpx

FAPI = "https://fapi.binance.com"
HL_INFO = "https://api.hyperliquid.xyz/info"
HL_WS = "wss://api.hyperliquid.xyz/ws"
import json, asyncio, ssl, collections

def is_hl(symbol):
    """Hyperliquid builder-dex symbols look like xyz:XYZ100."""
    return ":" in (symbol or "")

def norm_symbol(symbol):
    s = (symbol or "").strip()
    if ":" in s:
        dex, coin = s.split(":", 1)
        return dex.lower() + ":" + coin.upper()
    return s.upper()

def round_step(price):
    """auto price-row size ~2bps of price, snapped to 1/2/5 x 10^k."""
    raw = price * 0.0002
    if raw <= 0: return 0.01
    k = math.floor(math.log10(raw)); base = 10 ** k
    for m in (1, 2, 5, 10):
        if base * m >= raw: return round(base * m, 10)
    return base * 10

def _merge(cd, p, q, ts, maker, iv_ms, step):
    c0 = (ts // iv_ms) * iv_ms
    lvl = round(round(p / step) * step, 10)
    c = cd.get(c0)
    if c is None:
        c = cd[c0] = {"t0": c0, "step": step, "rows": {}, "o": p, "h": p, "l": p, "c": p, "bid": 0.0, "ask": 0.0}
    c["c"] = p
    if p > c["h"]: c["h"] = p
    if p < c["l"]: c["l"] = p
    row = c["rows"].get(lvl)
    if row is None: row = c["rows"][lvl] = [0.0, 0.0]
    if maker: row[0] += q; c["bid"] += q     # sell-initiated -> bid
    else:     row[1] += q; c["ask"] += q     # buy-initiated  -> ask

class FootStore:
    def __init__(self, interval_sec=300, step=None, max_candles=160):
        self.iv_ms = interval_sec * 1000
        self.fixed_step = step
        self.max_candles = max_candles
        self.cd = {}
        self.last_id = None
        self.lock = threading.Lock()
        self.connected = False
        self.last_update = 0.0
        self.last_price = None
        self._step = step
        self._stop = threading.Event()
        self._seen = collections.deque(maxlen=5000); self._seen_set = set()

    def close(self):
        """Stop a live Hyperliquid feed (no-op for Binance)."""
        self._stop.set()

    def _hl_merge(self, trades, step):
        for t in trades:
            tid = t.get("tid")
            if tid is not None:
                if tid in self._seen_set: continue
                if len(self._seen) == self._seen.maxlen: self._seen_set.discard(self._seen[0])
                self._seen.append(tid); self._seen_set.add(tid)
            # 'A' = seller hit the bid (sell-initiated), 'B' = buyer lifted the ask
            _merge(self.cd, float(t["px"]), float(t["sz"]), int(t["time"]), t["side"] == "A", self.iv_ms, step)
            self.last_price = float(t["px"])

    def _seed_hl(self, symbol, timeout=20):
        coin = norm_symbol(symbol)
        with httpx.Client(timeout=timeout) as cl:
            r = cl.post(HL_INFO, json={"type": "recentTrades", "coin": coin}); r.raise_for_status()
            recent = sorted(r.json(), key=lambda t: t["time"])
        if recent:
            step = self.fixed_step if self.fixed_step else round_step(float(recent[-1]["px"]))
        else:
            step = self.fixed_step or 1.0
        with self.lock:
            self._step = step; self.cd = {}
            self._hl_merge(recent, step)
            self.last_update = time.time(); self.connected = True
        threading.Thread(target=self._hl_ws_thread, args=(coin,), daemon=True).start()

    def _hl_ws_thread(self, coin):
        import websockets
        async def run():
            ctx = ssl.create_default_context()
            while not self._stop.is_set():
                try:
                    async with websockets.connect(HL_WS, ssl=ctx, ping_interval=20, open_timeout=15) as ws:
                        await ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "trades", "coin": coin}}))
                        with self.lock: self.connected = True
                        while not self._stop.is_set():
                            try:
                                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                            except asyncio.TimeoutError:
                                continue
                            if msg.get("channel") != "trades": continue
                            data = sorted(msg.get("data") or [], key=lambda t: t["time"])
                            with self.lock:
                                self._hl_merge(data, self._step or 1.0)
                                self.last_update = time.time(); self.connected = True
                                self._prune()
                except Exception:
                    with self.lock: self.connected = False
                    await asyncio.sleep(3)
        asyncio.run(run())

    def seed(self, symbol, minutes=60, max_pages=600, timeout=20):
        if is_hl(symbol):
            return self._seed_hl(symbol, timeout=timeout)
        end = int(time.time() * 1000); start = end - minutes * 60 * 1000
        sym = symbol.upper(); trades = []
        with httpx.Client(timeout=timeout) as cl:
            r = cl.get(f"{FAPI}/fapi/v1/aggTrades",
                       params={"symbol": sym, "startTime": start, "endTime": start + 60000, "limit": 1})
            r.raise_for_status(); boot = r.json()
            if not boot:
                r = cl.get(f"{FAPI}/fapi/v1/aggTrades", params={"symbol": sym, "limit": 1000})
                r.raise_for_status(); trades = r.json()
            else:
                fid = int(boot[0]["a"]); pages = 0
                while pages < max_pages:
                    r = cl.get(f"{FAPI}/fapi/v1/aggTrades", params={"symbol": sym, "fromId": fid, "limit": 1000})
                    r.raise_for_status(); b = r.json()
                    if not b: break
                    trades.extend(b); pages += 1
                    if int(b[-1]["T"]) > end or len(b) < 1000: break
                    fid = int(b[-1]["a"]) + 1
        if not trades: return
        step = self.fixed_step if self.fixed_step else round_step(float(trades[len(trades) // 2]["p"]))
        cd = {}; last_id = None
        for t in trades:
            ts = int(t["T"])
            if ts > end: continue
            _merge(cd, float(t["p"]), float(t["q"]), ts, bool(t["m"]), self.iv_ms, step)
            last_id = int(t["a"])
        with self.lock:
            self.cd = cd; self._step = step; self.last_id = last_id
            self.last_price = float(trades[-1]["p"]); self.last_update = time.time(); self.connected = True
            self._prune()

    def poll_once(self, symbol, timeout=15, max_loops=6):
        if is_hl(symbol): return 0          # Hyperliquid symbols are fed by the websocket thread
        if self.last_id is None: return 0
        sym = symbol.upper(); step = self._step or 0.01; got = 0
        with httpx.Client(timeout=timeout) as cl:
            fid = self.last_id + 1; loops = 0
            while loops < max_loops:
                r = cl.get(f"{FAPI}/fapi/v1/aggTrades", params={"symbol": sym, "fromId": fid, "limit": 1000})
                r.raise_for_status(); b = r.json()
                if not b: break
                with self.lock:
                    for t in b:
                        _merge(self.cd, float(t["p"]), float(t["q"]), int(t["T"]), bool(t["m"]), self.iv_ms, step)
                    self.last_id = int(b[-1]["a"]); self.last_price = float(b[-1]["p"])
                    self.last_update = time.time(); self.connected = True
                    self._prune()
                got += len(b); loops += 1
                if len(b) < 1000: break
                fid = self.last_id + 1
        return got

    def _prune(self):
        if len(self.cd) > self.max_candles:
            for k in sorted(self.cd)[:-self.max_candles]:
                del self.cd[k]

    def snapshot(self):
        with self.lock:
            cands = []
            for c0 in sorted(self.cd):
                c = self.cd[c0]
                cands.append({"t0": c["t0"], "step": c["step"], "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"],
                              "bid": c["bid"], "ask": c["ask"], "delta": c["ask"] - c["bid"],
                              "rows": {k: (v[0], v[1]) for k, v in c["rows"].items()}})
            return cands, self.connected, self.last_update, self.last_price, (self._step or 0.0)

def imbalances(rows, step, ratio=3.0):
    """diagonal: bull at P if ask[P] >= ratio*bid[P-step]; bear at P if bid[P] >= ratio*ask[P+step]."""
    bull = []; bear = []
    for lvl, (bidv, askv) in rows.items():
        below = rows.get(round(lvl - step, 10)); above = rows.get(round(lvl + step, 10))
        if below and below[0] > 0 and askv >= ratio * below[0]: bull.append(lvl)
        if above and above[1] > 0 and bidv >= ratio * above[1]: bear.append(lvl)
    return sorted(bull), sorted(bear)

def stacks(levels, step, min_run=3):
    if not levels: return []
    out = []; run = [levels[0]]
    for lvl in levels[1:]:
        if abs(lvl - run[-1] - step) < step * 0.25: run.append(lvl)
        else:
            if len(run) >= min_run: out.append((run[0], run[-1], len(run)))
            run = [lvl]
    if len(run) >= min_run: out.append((run[0], run[-1], len(run)))
    return out

def list_perp_symbols(timeout=20):
    """All live USDT-margined PERPETUAL symbols on Binance futures, sorted."""
    with httpx.Client(timeout=timeout) as cl:
        r = cl.get(f"{FAPI}/fapi/v1/exchangeInfo"); r.raise_for_status()
        d = r.json()
    out = []
    for s in d.get("symbols", []):
        if (s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING"
                and s.get("quoteAsset") == "USDT"):
            out.append(s["symbol"])
    out = sorted(out)
    try:   # add the trade.xyz markets (indices, stocks, commodities) from Hyperliquid
        with httpx.Client(timeout=timeout) as cl:
            r = cl.post(HL_INFO, json={"type": "meta", "dex": "xyz"}); r.raise_for_status()
            hl = [u["name"] for u in r.json().get("universe", []) if not u.get("isDelisted")]
        out = sorted(hl, key=lambda s: (s != "xyz:XYZ100", s)) + out
    except Exception:
        pass
    return out


def or_levels(symbol, timeout=20):
    """Latest New York opening range (09:30-10:00 NY) from 5m candles: hi, lo, mid, volume POC."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    NY = ZoneInfo("America/New_York")
    with httpx.Client(timeout=timeout) as cl:
        if is_hl(symbol):
            r = cl.post(HL_INFO, json={"type": "candleSnapshot", "req": {"coin": norm_symbol(symbol), "interval": "5m",
                                                                           "startTime": int(time.time() * 1000) - 5 * 86400000}})
            r.raise_for_status()
            k = [(int(x["t"]), float(x["h"]), float(x["l"]), float(x["v"])) for x in r.json()]
        else:
            r = cl.get(f"{FAPI}/fapi/v1/klines", params={"symbol": symbol.upper(), "interval": "5m", "limit": 1500})
            r.raise_for_status()
            k = [(int(x[0]), float(x[2]), float(x[3]), float(x[5])) for x in r.json()]
    if not k: return None
    now = k[-1][0]
    last = dt.datetime.fromtimestamp(now / 1000, dt.timezone.utc).astimezone(NY)
    for back in range(6):
        d = (last - dt.timedelta(days=back)).date()
        if d.weekday() >= 5: continue
        ams = int(dt.datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY).timestamp() * 1000); bms = ams + 30 * 60000
        if now < ams: continue
        w = [x for x in k if ams <= x[0] < bms]
        if not w: return None
        hi = max(x[1] for x in w); lo = min(x[2] for x in w)
        nb = max(20, min(200, int(round(hi - lo)) or 20)); bw = (hi - lo) / nb if hi > lo else 1.0
        vol = [0.0] * nb
        for _, h, l, v in w:
            i0 = max(0, int((l - lo) / bw)); i1 = min(nb - 1, int((h - lo) / bw)); cnt = i1 - i0 + 1
            for j in range(i0, i1 + 1): vol[j] += v / cnt
        poc = lo + (vol.index(max(vol)) + 0.5) * bw
        return {"hi": hi, "lo": lo, "mid": (hi + lo) / 2, "poc": poc, "day": str(d), "forming": now < bms - 300000}
    return None
