"""zones.py - order-flow SETUP levels + first-touch tracking for Glenn's Footprint.

Turns the footprint's zones into persistent horizontal LEVELS and fires a
first-touch alert when price returns to one for the first time. This is the
4-step pattern from the Tradeify order-flow lesson:

    form the zone  ->  price moves 1-2 rows away  ->  price pulls back  ->
    ACT on the FIRST touch only (retire the level after, no retest nagging).

Three level kinds are detected, matching the lesson's three setups:
  * stacked-imb : 3+ diagonal imbalances in a row   (Setup 3)
  * poc-stack   : 2+ consecutive candles sharing POC (Setup 2)
  * hvn         : the biggest high-volume nodes      (Setup 1)

Pure functions + a small stateful tracker, so it can be unit-tested headless
and dropped into fp_app.py with a few lines.
"""
import fp_core as core


def poc_of(rows):
    """Point of Control (price row with the most total volume) for a candle."""
    if not rows:
        return None
    return max(rows.items(), key=lambda kv: (kv[1][0] + kv[1][1]))[0]


def detect_levels(cands, step, ratio=3.0):
    """Return candidate zone levels from the recent footprint candles.
    Each level: {lo, hi, price, kind, dir, cnt}."""
    levels = []
    n = len(cands)
    if n == 0 or not step or step <= 0:
        return levels

    # Setup 3 -- stacked diagonal imbalances, per candle
    for c in cands:
        rows = c.get("rows") or {}
        if not rows:
            continue
        bull, bear = core.imbalances(rows, step, ratio)
        for (a, b, cnt) in core.stacks(bull, step):
            levels.append({"lo": a, "hi": b, "price": (a + b) / 2.0,
                           "kind": "stacked-imb", "dir": "bull", "cnt": cnt})
        for (a, b, cnt) in core.stacks(bear, step):
            levels.append({"lo": a, "hi": b, "price": (a + b) / 2.0,
                           "kind": "stacked-imb", "dir": "bear", "cnt": cnt})

    # Setup 2 -- aligned POCs across >=2 consecutive candles
    pocs = [poc_of(c.get("rows") or {}) for c in cands]
    i = 0
    while i < n:
        if pocs[i] is None:
            i += 1
            continue
        run = [i]
        j = i + 1
        while j < n and pocs[j] is not None and abs(pocs[j] - pocs[i]) <= step:
            run.append(j)
            j += 1
        if len(run) >= 2:
            price = sum(pocs[k] for k in run) / len(run)
            levels.append({"lo": price - step / 2.0, "hi": price + step / 2.0,
                           "price": price, "kind": "poc-stack", "dir": "both", "cnt": len(run)})
        i = max(j, i + 1)

    # Setup 1 -- high-volume nodes: biggest local-peak volume rows over the window
    vbl = {}
    for c in cands:
        for lvl, (bv, av) in (c.get("rows") or {}).items():
            vbl[lvl] = vbl.get(lvl, 0.0) + bv + av
    if vbl:
        avg = sum(vbl.values()) / len(vbl)
        peaks = []
        for lvl, v in vbl.items():
            up = vbl.get(round(lvl + step, 10), 0.0)
            dn = vbl.get(round(lvl - step, 10), 0.0)
            if v >= avg * 3 and v >= up and v >= dn:
                peaks.append((v, lvl))
        peaks.sort(reverse=True)
        for _v, lvl in peaks[:4]:
            levels.append({"lo": lvl - step / 2.0, "hi": lvl + step / 2.0,
                           "price": lvl, "kind": "hvn", "dir": "both", "cnt": 1})
    return levels


class ZoneTracker:
    """Persists levels across draws and fires once on the FIRST touch after
    price has moved away. Lifecycle per level: forming -> armed -> touched."""

    def __init__(self, max_levels=60):
        self.levels = {}
        self.max_levels = max_levels

    @staticmethod
    def _key(lv, step):
        return (lv["kind"], lv["dir"], int(round(lv["price"] / step)))

    def update(self, cands, step, last_price, ratio=3.0):
        """Returns (all_tracked_levels, first_touches_this_update)."""
        touches = []
        if not cands or last_price is None or not step or step <= 0:
            return list(self.levels.values()), touches

        # register / refresh detected levels
        for lv in detect_levels(cands, step, ratio):
            k = self._key(lv, step)
            cur = self.levels.get(k)
            if cur is None:
                d = dict(lv)
                d["status"] = "forming"
                d["armed"] = False
                d["triggered"] = False
                self.levels[k] = d
            elif not cur["triggered"]:
                cur["lo"] = min(cur["lo"], lv["lo"])
                cur["hi"] = max(cur["hi"], lv["hi"])
                cur["cnt"] = max(cur.get("cnt", 1), lv.get("cnt", 1))

        # advance lifecycle against current price
        for lv in self.levels.values():
            if lv["triggered"]:
                continue
            lo, hi = lv["lo"], lv["hi"]
            moved_away = (last_price > hi + 2 * step) or (last_price < lo - 2 * step)
            back_in = (lo - 0.5 * step) <= last_price <= (hi + 0.5 * step)
            if not lv["armed"]:
                if moved_away:
                    lv["armed"] = True
                    lv["status"] = "armed"
            elif back_in:
                lv["triggered"] = True
                lv["status"] = "touched"
                touches.append(lv)

        # prune: triggered first, then oldest forming, to stay under the cap
        if len(self.levels) > self.max_levels:
            for k in [k for k, v in self.levels.items() if v["triggered"]]:
                if len(self.levels) <= self.max_levels:
                    break
                self.levels.pop(k, None)
            while len(self.levels) > self.max_levels:
                dropped = False
                for k, v in list(self.levels.items()):
                    if not v["armed"] and not v["triggered"]:
                        self.levels.pop(k, None)
                        dropped = True
                        break
                if not dropped:
                    break

        return list(self.levels.values()), touches
