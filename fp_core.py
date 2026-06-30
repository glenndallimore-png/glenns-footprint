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

    def seed(self, symbol, minutes=60, max_pages=600, timeout=20):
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
    return sorted(out)
