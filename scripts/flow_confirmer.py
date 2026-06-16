#!/usr/bin/env python
"""#2 Re-test: does daily taker-FLOW confirmation improve the trend/defensive overlay?

The one robust artifact is the BTC-trend long/flat overlay (risk-managed beta). Its failure
mode is whipsaw + bull-trap bounces (D3: 'btc_up' in a bear = thin-flow rallies). Daily
taker-buy ratio is a NEW orthogonal input that may distinguish a real buy-pressure trend
from a thin-flow bounce. Compare on 6y Binance daily:
  EW_BH; overlay_price (long EW when BTC>MA, else cash); overlay_flow (long only when BTC>MA
  AND BTC's recent taker-buy ratio confirms buy pressure). Metrics over full cycle + per year
  + day-block bootstrap Calmar CI + flip(whipsaw) counts. Edge = flow overlay beats price
  overlay on Calmar with separated bootstrap CI (i.e. flow shaves whipsaw / dodges bull traps).
ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, random, sys
from pathlib import Path

MAW = 50          # BTC trend MA (days)
TBRW = 7          # taker-buy ratio lookback (days)
COST = 0.002


def load(p):
    d = []
    for r in csv.reader(gzip.open(p, "rt", encoding="utf-8", newline="")):
        if r[0] == "symbol" or r[15] == "false":
            continue
        qv = float(r[11]); tb = float(r[14])
        d.append((r[4][:10], float(r[9]), (tb / qv) if qv > 0 else 0.5))
    return d


def metrics(eq, dates):
    if len(eq) < 3: return (0, 0, 0, 0)
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    tot = eq[-1] / eq[0] - 1; cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1 if eq[-1] > 0 else -1
    peak = eq[0]; mdd = 0
    for v in eq:
        peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    return (tot * 100, cagr * 100, mdd * 100, (cagr / mdd if mdd > 0 else 0))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    btc = load(d1 / "BTCUSDT.csv.gz")
    bdt = [x[0] for x in btc]; bcl = [x[1] for x in btc]; btbr = [x[2] for x in btc]
    bi = {d: i for i, d in enumerate(bdt)}
    coins = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if p.exists() and s["binance_spot"] != "BTCUSDT":
            coins[s["base"]] = {d: c for d, c, _ in load(p)}
    dates = sorted(set(bdt) & set().union(*[set(c) for c in coins.values()]))

    def ew_ret(i):
        v = []
        for c in coins.values():
            a = c.get(dates[i]); b = c.get(dates[i - 1])
            if a and b and b > 0: v.append(a / b - 1)
        return sum(v) / len(v) if v else 0.0
    def btc_up(d):
        i = bi.get(d)
        if i is None or i < MAW: return False
        return bcl[i - 1] > sum(bcl[i - MAW:i]) / MAW
    def flow_ok(d):
        i = bi.get(d)
        if i is None or i < TBRW: return False
        return sum(btbr[i - TBRW:i]) / TBRW > 0.5

    strat = ("EW_BH", "overlay_price", "overlay_flow")
    eq = {s: [1.0] for s in strat}; flips = {"price": 0, "flow": 0}
    prev = {"price": 0, "flow": 0}
    byyear = {s: {} for s in strat}
    for i in range(1, len(dates)):
        d = dates[i]; r = ew_ret(i)
        up = btc_up(d); fl = up and flow_ok(d)
        pos_p = 1 if up else 0; pos_f = 1 if fl else 0
        if pos_p != prev["price"]: flips["price"] += 1; prev["price"] = pos_p
        if pos_f != prev["flow"]: flips["flow"] += 1; prev["flow"] = pos_f
        eq["EW_BH"].append(eq["EW_BH"][-1] * (1 + r))
        eq["overlay_price"].append(eq["overlay_price"][-1] * (1 + (r if up else 0)) * (1 - (COST if (i % 7 == 0 and up) else 0)))
        eq["overlay_flow"].append(eq["overlay_flow"][-1] * (1 + (r if fl else 0)) * (1 - (COST if (i % 7 == 0 and fl) else 0)))
        y = d[:4]
        for s in strat:
            byyear[s].setdefault(y, [1.0]); byyear[s][y].append(byyear[s][y][-1] * (eq[s][-1] / eq[s][-2]))

    rng = random.Random(3)
    def boot_calmar(s):
        rets = [eq[s][i] / eq[s][i - 1] - 1 for i in range(1, len(eq[s]))]
        n = len(rets); cs = []
        for _ in range(500):
            out = []
            while len(out) < n:
                st = rng.randrange(n - 21); out.extend(rets[st:st + 21])
            e = [1.0]
            for x in out[:n]: e.append(e[-1] * (1 + x))
            cs.append(metrics(e, dates[:n + 1])[3])
        cs.sort(); return cs[25], cs[250], cs[474]

    years = sorted(set(d[:4] for d in dates))
    L = [f"# #2 Flow-confirmer overlay (Binance daily {dates[0]}..{dates[-1]}, {len(coins)} alts)\n"]
    L.append(f"overlay_price: long EW when BTC>MA{MAW}; overlay_flow: + BTC {TBRW}d taker-buy>0.5. 20bps rebal.\n")
    L.append(f"{'strategy':>14} {'total%':>9} {'CAGR%':>7} {'MDD%':>6} {'Calmar':>7} {'flips':>6}")
    for s in strat:
        m = metrics(eq[s], dates)
        fl = flips.get("price" if s == "overlay_price" else "flow", "") if s != "EW_BH" else ""
        L.append(f"{s:>14} {m[0]:>9.0f} {m[1]:>7.0f} {m[2]:>6.0f} {m[3]:>7.2f} {str(fl):>6}")
    for s in ("overlay_price", "overlay_flow"):
        lo, md, hi = boot_calmar(s)
        L.append(f"  {s} Calmar bootstrap 5/50/95: {lo:.2f}/{md:.2f}/{hi:.2f}")
    L.append("\n## per-year total return %")
    L.append("  " + "".join(f"{y[2:]:>7}" for y in years))
    for s in strat:
        L.append(f"  {s:>14}" + "".join(f"{(byyear[s].get(y,[1,1])[-1]-1)*100:>7.0f}" for y in years))
    L.append("\nEdge if overlay_flow Calmar > overlay_price AND fewer flips AND bootstrap CIs favor flow.")
    L.append("If ~equal, flow adds nothing beyond price (momentum subsumes it).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "flow-confirmer.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "flow-confirmer.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
