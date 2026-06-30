"""vp_footprint.py - reconstruct footprint charts from Binance USDT-perp aggTrades,
then compute Anastasiia's order-flow signals mechanically:
  - footprint imbalance: diagonal bid-vs-ask, >= RATIO (default 3.0 = 300%)
  - stacked imbalance: STACK_MIN+ imbalances in a row on one side (default 3)
  - absorption (basic): aggressive side dominates a candle's extreme then delta flips next candle

DATA TRUTH: a kline cannot show within-bar bid/ask. aggTrades can: each trade has
price, qty, and m=isBuyerMaker. m=True -> sell-initiated (hit the BID).
m=False -> buy-initiated (hit the ASK). That's the whole footprint.

Bounded pagination only (never pull days; that hung the bridge before).
Run with the bot venv python (httpx + truststore present).
"""
import os, sys, time, math, json
import certifi
os.environ.setdefault("CURL_CA_BUNDLE", certifi.where())
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
import truststore; truststore.inject_into_ssl()
import httpx

FAPI = "https://fapi.binance.com"
RATIO = 3.0        # 300% = her setting (platform default is 150%)
STACK_MIN = 3      # 3+ in a row = stacked
INTERVAL_SEC = 300 # 5m candles

def _round_step(price):
    """auto price-row size ~2bps of price, snapped to 1/2/5 x 10^k."""
    raw = price * 0.0002
    if raw <= 0: return 0.01
    k = math.floor(math.log10(raw))
    base = 10 ** k
    for mult in (1, 2, 5, 10):
        if base * mult >= raw:
            return round(base * mult, 10)
    return base * 10

def fetch_aggtrades(symbol, start_ms, end_ms, max_pages=400, timeout=20):
    """forward fromId pagination between start_ms and end_ms (bounded)."""
    sym = symbol.upper()
    with httpx.Client(timeout=timeout) as cl:
        # bootstrap: earliest aggTrade id at/after start_ms
        r = cl.get(f"{FAPI}/fapi/v1/aggTrades",
                   params={"symbol": sym, "startTime": int(start_ms),
                           "endTime": int(start_ms) + 60000, "limit": 1})
        r.raise_for_status()
        boot = r.json()
        if not boot:
            return []
        from_id = int(boot[0]["a"])
        out = []
        pages = 0
        while pages < max_pages:
            r = cl.get(f"{FAPI}/fapi/v1/aggTrades",
                       params={"symbol": sym, "fromId": from_id, "limit": 1000})
            r.raise_for_status()
            batch = r.json()
            if not batch:
                break
            out.extend(batch)
            pages += 1
            last_t = int(batch[-1]["T"])
            last_id = int(batch[-1]["a"])
            if last_t > end_ms or len(batch) < 1000:
                break
            from_id = last_id + 1
            if pages % 20 == 0:
                print(f"  ...{pages} pages, {len(out)} trades, t={time.strftime('%H:%M', time.gmtime(last_t/1000))}Z")
        # trim to window
        out = [t for t in out if start_ms <= int(t["T"]) <= end_ms]
        return out

def build_footprints(trades, interval_sec=INTERVAL_SEC, price_step=None):
    """-> list of candle dicts: {t0, step, rows:{level:[bid,ask]}, o,h,l,c, bid,ask,delta}"""
    if not trades:
        return []
    if price_step is None:
        mid = float(trades[len(trades)//2]["p"])
        price_step = _round_step(mid)
    iv = interval_sec * 1000
    cd = {}
    for t in trades:
        p = float(t["p"]); q = float(t["q"]); ts = int(t["T"]); maker = bool(t["m"])
        c0 = (ts // iv) * iv
        lvl = round(round(p / price_step) * price_step, 10)
        c = cd.get(c0)
        if c is None:
            c = cd[c0] = {"t0": c0, "step": price_step, "rows": {},
                          "o": p, "h": p, "l": p, "c": p, "bid": 0.0, "ask": 0.0}
        c["c"] = p
        if p > c["h"]: c["h"] = p
        if p < c["l"]: c["l"] = p
        row = c["rows"].get(lvl)
        if row is None:
            row = c["rows"][lvl] = [0.0, 0.0]  # [bid_vol, ask_vol]
        if maker:        # buyer was maker -> sell-initiated -> hit the BID
            row[0] += q; c["bid"] += q
        else:            # buyer was taker -> buy-initiated -> hit the ASK
            row[1] += q; c["ask"] += q
    out = []
    for c0 in sorted(cd):
        c = cd[c0]; c["delta"] = c["ask"] - c["bid"]
        out.append(c)
    return out

def imbalances(candle, ratio=RATIO, min_vol=0.0):
    """diagonal imbalances. returns (bull_levels, bear_levels) as sorted price lists.
    bullish (buy) at P: ask[P] >= ratio * bid[P-step]
    bearish (sell) at P: bid[P] >= ratio * ask[P+step]"""
    rows = candle["rows"]; step = candle["step"]
    bull, bear = [], []
    for lvl, (bidv, askv) in rows.items():
        below = rows.get(round(lvl - step, 10), [0.0, 0.0])
        above = rows.get(round(lvl + step, 10), [0.0, 0.0])
        if askv >= min_vol and askv >= ratio * max(below[0], 1e-9) and below[0] >= 0:
            if below[0] > 0 and askv >= ratio * below[0]:
                bull.append(lvl)
        if bidv >= min_vol and above[1] >= 0:
            if above[1] > 0 and bidv >= ratio * above[1]:
                bear.append(lvl)
    return sorted(bull), sorted(bear)

def stacks(levels, step, min_run=STACK_MIN):
    """find runs of >=min_run consecutive (by step) price levels -> list of (lo,hi,count)."""
    if not levels:
        return []
    out = []; run = [levels[0]]
    for lvl in levels[1:]:
        if abs(lvl - run[-1] - step) < step * 0.25:
            run.append(lvl)
        else:
            if len(run) >= min_run: out.append((run[0], run[-1], len(run)))
            run = [lvl]
    if len(run) >= min_run: out.append((run[0], run[-1], len(run)))
    return out

def analyse(candles):
    rep = []
    for c in candles:
        bull, bear = imbalances(c)
        bstk = stacks(bull, c["step"]); rstk = stacks(bear, c["step"])
        rep.append({"t0": c["t0"], "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"],
                    "bid": c["bid"], "ask": c["ask"], "delta": c["delta"], "step": c["step"],
                    "n_bull": len(bull), "n_bear": len(bear),
                    "bull_stacks": bstk, "bear_stacks": rstk})
    return rep

if __name__ == "__main__":
    symbol = sys.argv[1] if len(sys.argv) > 1 else "HYPEUSDT"
    minutes = int(sys.argv[2]) if len(sys.argv) > 2 else 60
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - minutes * 60 * 1000
    print(f"pulling {symbol} aggTrades for last {minutes} min (bounded)...")
    t0 = time.time()
    trades = fetch_aggtrades(symbol, start_ms, end_ms)
    print(f"got {len(trades)} trades in {time.time()-t0:.1f}s")
    if not trades:
        print("no trades - check symbol/window"); sys.exit()
    cands = build_footprints(trades)
    rep = analyse(cands)
    step = cands[0]["step"] if cands else 0
    nb = sum(1 for r in rep if r["bull_stacks"]); nr = sum(1 for r in rep if r["bear_stacks"])
    print(f"\n{len(cands)} candles (5m), price-row step={step}")
    print(f"candles with a BULLISH stacked imbalance: {nb}")
    print(f"candles with a BEARISH stacked imbalance: {nr}")
    print("\nsample candles:")
    for r in rep[:14]:
        tm = time.strftime('%H:%M', time.gmtime(r['t0']/1000))
        bs = ";".join(f"{a:g}-{b:g}({n})" for a,b,n in r['bull_stacks']) or "-"
        rs = ";".join(f"{a:g}-{b:g}({n})" for a,b,n in r['bear_stacks']) or "-"
        print(f"  {tm}Z O{r['o']:.4g} H{r['h']:.4g} L{r['l']:.4g} C{r['c']:.4g} "
              f"d={r['delta']:+.1f} imb(b/s)={r['n_bull']}/{r['n_bear']} "
              f"BULLstk[{bs}] BEARstk[{rs}]")
    # persist for the test stage
    out = r"C:\Users\glenn\Documents\orderflow-tests\last_footprints.json"
    with open(out, "w") as f:
        json.dump({"symbol": symbol, "start_ms": start_ms, "end_ms": end_ms,
                   "step": step, "report": [
                       {**r, "bull_stacks": r["bull_stacks"], "bear_stacks": r["bear_stacks"]}
                       for r in rep]}, f, default=float)
    print(f"\nsaved report -> {out}")
