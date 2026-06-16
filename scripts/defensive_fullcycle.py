#!/usr/bin/env python
"""Direction 4: defensive overlay across a FULL 2020-2022 cycle (bull + bear).

P2 showed a BTC-trend defensive overlay (hold equal-weight only when BTC 30d trend>0,
else cash) cut drawdown -57.6%->-33.5% -- but only in ONE alt-bear sample, where cash
trivially wins. The honest test of a capital-preservation product is cross-cycle: does
it capture bull upside AND dodge bear drawdown, beating the dumb alternatives (BTC
buy-hold, BTC-defensive, 100% cash)? This pulls REAL Binance daily USDT closes for
2020-01..2022-12 (bull 2020-21 + bear 2022), builds the same strategies, and scores
them on total return, CAGR, maxDD, Calmar (CAGR/MDD), Ulcer index, and time-in-
drawdown. Data cached. No new infra (public API). ASCII output.
"""
from __future__ import annotations
import argparse, datetime, json, math, sys, time, urllib.request
from pathlib import Path

START_MS = 1577836800000   # 2020-01-01
END_MS = 1672444800000     # 2022-12-31
REBAL = 7
UNIVERSE = "ETH XRP LTC BCH ADA DOT LINK XLM TRX ETC ATOM XMR EOS XTZ ALGO AAVE SOL AVAX MATIC FIL"


def binance_daily_range(sym, cache):
    if sym in cache:
        return cache[sym]
    out = {}; start = START_MS
    try:
        while start < END_MS:
            url = (f"https://api.binance.com/api/v3/klines?symbol={sym}"
                   f"&interval=1d&startTime={start}&endTime={END_MS}&limit=1000")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = json.loads(urllib.request.urlopen(req, timeout=25).read())
            if not data:
                break
            for k in data:
                d = datetime.datetime.utcfromtimestamp(k[0] / 1000).strftime("%Y-%m-%d")
                out[d] = float(k[4])
            start = data[-1][0] + 86400000
            if len(data) < 1000:
                break
            time.sleep(0.15)
    except Exception as e:
        print(f"  {sym} ERR {e}", flush=True)
    cache[sym] = out
    return out


def metrics(eq, dates):
    if len(eq) < 2:
        return (0, 0, 0, 0, 0, 0)
    tot = eq[-1] / eq[0] - 1
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1
    peak = eq[0]; mdd = 0.0; uw = 0.0; ndd = 0; sq = 0.0
    for v in eq:
        peak = max(peak, v); dd = (peak - v) / peak if peak > 0 else 0
        mdd = max(mdd, dd); sq += dd * dd
        if dd > 1e-9: ndd += 1
    ulcer = math.sqrt(sq / len(eq)) * 100
    calmar = cagr / mdd if mdd > 0 else 0.0
    tdd = ndd / len(eq) * 100
    return (tot * 100, cagr * 100, mdd * 100, calmar, ulcer, tdd)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cpath = args.output_dir / "binance_cycle_cache.json"
    cache = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}

    btc = binance_daily_range("BTCUSDT", cache)
    coins = {}
    for b in UNIVERSE.split():
        d = binance_daily_range(b + "USDT", cache)
        if d:
            coins[b] = d
        print(f"{b}: {len(d)} days", flush=True)
    cpath.write_text(json.dumps(cache), encoding="utf-8")

    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    # require coins present from near the start (cross-cycle); keep those with >=95% coverage
    keep = {b: c for b, c in coins.items() if sum(1 for d in dates if d in c) >= 0.95 * len(dates)}
    print(f"coins kept (>=95% coverage 2020-2022): {sorted(keep)}", flush=True)

    btc_close = [btc.get(d) for d in dates]
    def ret(c, i):
        a = c.get(dates[i]); b = c.get(dates[i - 1])
        return (a / b - 1) if (a and b and b > 0) else 0.0
    def btc_mom(i):
        if i < 31: return None
        a = btc_close[i - 1]; b = btc_close[i - 31]
        return (a / b - 1) if (a and b and b > 0) else None

    strat = ("BTC_BH", "BTC_defensive", "EW_BH", "EW_defensive", "cash")
    eq = {s: [1.0] for s in strat}
    for i in range(1, len(dates)):
        avail = [b for b in keep if dates[i] in keep[b] and dates[i - 1] in keep[b]]
        rb = (btc_close[i] / btc_close[i - 1] - 1) if (btc_close[i] and btc_close[i - 1]) else 0.0
        rew = sum(ret(keep[b], i) for b in avail) / len(avail) if avail else 0.0
        bm = btc_mom(i); inmkt = (bm is not None and bm > 0)
        rebal = (i % REBAL == 0)
        eq["BTC_BH"].append(eq["BTC_BH"][-1] * (1 + rb))
        eq["BTC_defensive"].append(eq["BTC_defensive"][-1] * (1 + (rb if inmkt else 0.0)) * (1 - (0.002 if rebal and inmkt else 0)))
        eq["EW_BH"].append(eq["EW_BH"][-1] * (1 + rew))
        eq["EW_defensive"].append(eq["EW_defensive"][-1] * (1 + (rew if inmkt else 0.0)) * (1 - (0.002 if rebal and inmkt else 0)))
        eq["cash"].append(1.0)

    L = [f"# Defensive overlay across a FULL cycle (Binance daily {dates[0]}..{dates[-1]}, {len(keep)} alts)\n"]
    L.append("Defensive = hold only when BTC 30d trend>0, else cash. Full cycle = bull 2020-21 + bear 2022.\n")
    L.append(f"{'strategy':>14} {'totRet%':>9} {'CAGR%':>8} {'maxDD%':>8} {'Calmar':>7} {'Ulcer':>7} {'tInDD%':>7}")
    for s in strat:
        m = metrics(eq[s], dates)
        L.append(f"{s:>14} {m[0]:>9.1f} {m[1]:>8.1f} {m[2]:>8.1f} {m[3]:>7.2f} {m[4]:>7.1f} {m[5]:>7.0f}")
    L.append("\nProduct test: EW_defensive is a real preservation product only if its Calmar/Ulcer")
    L.append("beat BOTH BTC_BH and cash across the full cycle (capturing bull upside, dodging bear).")
    L.append("If it only beats them in the bear sub-period, it is a tactical de-risk switch, not a")
    L.append("standalone strategy.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "defensive-fullcycle.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "defensive-fullcycle.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
