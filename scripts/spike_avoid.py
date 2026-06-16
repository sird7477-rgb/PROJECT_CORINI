#!/usr/bin/env python
"""#1 Spike-AVOID overlay: does de-risking around abnormal-vol/spike days reduce drawdown?

The abnormal-event study showed CATCHING spikes loses; the value (if any) is AVOIDING them
(tail MAE -8 to -11%). Deployable form: add a 'flatten when an abnormal spike/high-vol day
is detected' rule on top of the EW position and the trend-defensive overlay, and see if it
improves Calmar/MDD/Ulcer without killing return. Spike-day proxy on daily bars: BTC |daily
return| > SPIKE% OR basket 5d realized vol elevated -> go to cash for that day + COOLDOWN
days. 6y Binance daily. ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, sys
from pathlib import Path

MAW = 50
SPIKE = 0.08          # BTC daily |return| >= 8% = spike day
COOLDOWN = 3          # days to stay flat after a spike
VOLW, VOLMULT = 5, 2.0   # 5d vol > VOLMULT x 90d vol -> elevated
COST = 0.002


def load_close(p):
    out = {}
    for r in csv.reader(gzip.open(p, "rt", encoding="utf-8", newline="")):
        if r[0] == "symbol" or r[15] == "false":
            continue
        out[r[4][:10]] = float(r[9])
    return out


def metrics(eq, dates):
    if len(eq) < 3: return (0, 0, 0, 0, 0)
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1 if eq[-1] > 0 else -1
    peak = eq[0]; mdd = 0; sq = 0
    for v in eq:
        peak = max(peak, v); dd = (peak - v) / peak if peak > 0 else 0; mdd = max(mdd, dd); sq += dd * dd
    return ((eq[-1] / eq[0] - 1) * 100, cagr * 100, mdd * 100, (cagr / mdd if mdd > 0 else 0), math.sqrt(sq / len(eq)) * 100)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    btc = load_close(d1 / "BTCUSDT.csv.gz")
    coins = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if p.exists() and s["binance_spot"] != "BTCUSDT":
            coins[s["base"]] = load_close(p)
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    bcl = [btc.get(d) for d in dates]

    def ret(c, i):
        a = c.get(dates[i]); b = c.get(dates[i - 1]); return (a / b - 1) if (a and b and b > 0) else None
    def btc_up(i):
        return i >= MAW + 1 and bcl[i - 1] and bcl[i - 1] > sum(x for x in bcl[i - MAW - 1:i - 1] if x) / MAW
    def btc_ret(i):
        return (bcl[i] / bcl[i - 1] - 1) if (bcl[i] and bcl[i - 1]) else 0.0
    def basket_vol(i, w):
        rs = []
        for j in range(max(1, i - w), i):
            v = [ret(c, j) for c in coins.values()]; v = [x for x in v if x is not None]
            if v: rs.append(sum(v) / len(v))
        if len(rs) < 3: return None
        m = sum(rs) / len(rs); return (sum((x - m) ** 2 for x in rs) / len(rs)) ** 0.5

    strat = ("EW_BH", "trend_def", "spike_avoid", "trend_def+spike")
    eq = {s: [1.0] for s in strat}; byyear = {s: {} for s in strat}
    flat_until = -1
    for i in range(1, len(dates)):
        r = None
        vals = [ret(c, i) for c in coins.values()]; vals = [x for x in vals if x is not None]
        r = sum(vals) / len(vals) if vals else 0.0
        # spike detection using info through i-1 (decision before day i return)
        spike = abs(btc_ret(i - 1)) >= SPIKE if i >= 2 else False
        v5 = basket_vol(i, VOLW); v90 = basket_vol(i, 90)
        elevated = (v5 is not None and v90 and v5 > VOLMULT * v90)
        if spike or elevated:
            flat_until = i + COOLDOWN
        derisk = i <= flat_until
        up = btc_up(i)
        eq["EW_BH"].append(eq["EW_BH"][-1] * (1 + r))
        eq["trend_def"].append(eq["trend_def"][-1] * (1 + (r if up else 0)))
        eq["spike_avoid"].append(eq["spike_avoid"][-1] * (1 + (0.0 if derisk else r)))
        eq["trend_def+spike"].append(eq["trend_def+spike"][-1] * (1 + (r if (up and not derisk) else 0)))
        y = dates[i][:4]
        for s in strat:
            byyear[s].setdefault(y, [1.0]); byyear[s][y].append(byyear[s][y][-1] * (eq[s][-1] / eq[s][-2]))

    years = sorted(set(d[:4] for d in dates))
    L = [f"# #1 Spike-AVOID overlay ({dates[0]}..{dates[-1]}, {len(coins)} alts)\n"]
    L.append(f"de-risk to cash when BTC |daily|>={SPIKE*100:.0f}% OR basket 5d-vol>{VOLMULT}x90d, for +{COOLDOWN}d\n")
    L.append(f"{'strategy':>16} {'total%':>10} {'CAGR%':>7} {'MDD%':>6} {'Calmar':>7} {'Ulcer':>7}")
    for s in strat:
        m = metrics(eq[s], dates)
        L.append(f"{s:>16} {m[0]:>10.0f} {m[1]:>7.0f} {m[2]:>6.0f} {m[3]:>7.2f} {m[4]:>7.1f}")
    L.append("\n## per-year total return %")
    L.append("  " + "".join(f"{y[2:]:>7}" for y in years))
    for s in strat:
        L.append(f"  {s:>16}" + "".join(f"{(byyear[s].get(y,[1,1])[-1]-1)*100:>7.0f}" for y in years))
    L.append("\nValue if trend_def+spike improves Calmar/MDD/Ulcer over trend_def without gutting return.")
    L.append("If ~equal, the trend overlay already dodges the bad regimes and spike-avoid adds nothing.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "spike-avoid.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "spike-avoid.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
