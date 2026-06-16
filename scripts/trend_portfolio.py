#!/usr/bin/env python
"""Proper multi-coin trend-following PORTFOLIO (one account), not BTC-gates-whole-basket.

Each coin is long/flat on its OWN trend (close > its MA_w). Among in-trend coins, weight
by inverse volatility (risk parity); TOTAL invested fraction scales with BREADTH
(n_in_trend / n_available) so the book naturally de-risks to cash in broad bears. Weekly
rebalance with turnover cost. Cash earns 0. Compared to EW buy-hold, BTC buy-hold, and the
BTC-gated EW overlay (D4 style). Full 8.8y + per-year. Survivorship caveat: the 75-coin
universe is current survivors -> absolute returns optimistic; judge RELATIVE shape + BTC.
ASCII output.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, sys
from pathlib import Path

COST = 0.002
REBAL = 7
VOL_LB = 30


def load_daily(p):
    out = {}
    for r in csv.DictReader(gzip.open(p, "rt", encoding="utf-8")):
        if r.get("is_real", "true") != "false":
            out[r["timestamp_utc"][:10]] = float(r["close"])
    return out


def metrics(eq, dates):
    if len(eq) < 3:
        return (0.0, 0.0, 0.0, 0.0)
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    tot = eq[-1] / eq[0] - 1
    cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1 if eq[-1] > 0 else -1.0
    peak = eq[0]; mdd = 0.0
    for v in eq:
        peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    return (tot * 100, cagr * 100, mdd * 100, (cagr / mdd if mdd > 0 else 0.0))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--ma", type=int, default=50)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    btc = load_daily(d1 / "BTCUSDT.csv.gz")
    coins = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if p.exists():
            coins[s["base"]] = load_daily(p)
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    N = len(dates)
    bc = [btc[d] for d in dates]
    # per-coin aligned close arrays (None if missing that date)
    close = {b: [c.get(d) for d in dates] for b, c in coins.items()}
    MA = args.ma

    def ret(arr, i):
        a = arr[i]; b = arr[i - 1]
        return (a / b - 1) if (a and b and b > 0) else None
    def ma_ok(arr, i, w):
        if i < w: return False
        seg = [arr[j] for j in range(i - w, i) if arr[j]]
        return len(seg) >= w * 0.6 and arr[i - 1] and arr[i - 1] > sum(seg) / len(seg)
    def vol(arr, i):
        rs = [ret(arr, j) for j in range(max(1, i - VOL_LB), i)]
        rs = [x for x in rs if x is not None]
        if len(rs) < 10: return None
        m = sum(rs) / len(rs)
        v = (sum((x - m) ** 2 for x in rs) / len(rs)) ** 0.5
        return v or None

    # trend portfolio: weekly target weights held between rebalances
    eq = [1.0]; w_prev = {}
    by_year_eq = {}
    for i in range(1, N):
        if (i % REBAL == 1) or not w_prev:
            avail = [b for b in coins if close[b][i - 1] is not None]
            intrend = [b for b in avail if ma_ok(close[b], i, MA)]
            raw = {}
            for b in intrend:
                v = vol(close[b], i)
                if v: raw[b] = 1.0 / v
            sw = sum(raw.values())
            participation = (len(intrend) / len(avail)) if avail else 0.0  # breadth -> exposure
            w_new = {b: (raw[b] / sw) * participation for b in raw} if sw > 0 else {}
            turn = sum(abs(w_new.get(b, 0) - w_prev.get(b, 0)) for b in set(w_new) | set(w_prev))
            cost = COST * turn
            w_prev = w_new
        else:
            cost = 0.0
        pr = 0.0
        for b, w in w_prev.items():
            r = ret(close[b], i)
            if r is not None:
                pr += w * r
        eq.append(eq[-1] * (1 + pr) * (1 - cost))
        by_year_eq.setdefault(dates[i][:4], [1.0]); by_year_eq[dates[i][:4]].append(by_year_eq[dates[i][:4]][-1] * (1 + pr) * (1 - cost))

    # benchmarks
    def ew_bh():
        e = [1.0]
        for i in range(1, N):
            rs = [ret(close[b], i) for b in coins]; rs = [x for x in rs if x is not None]
            e.append(e[-1] * (1 + (sum(rs) / len(rs) if rs else 0)))
        return e
    def btc_bh():
        e = [1.0]
        for i in range(1, N):
            e.append(e[-1] * bc[i] / bc[i - 1] if bc[i - 1] else e[-1])
        return e
    def btc_gated_ew():  # D4 style: hold EW only when BTC 30d trend up
        e = [1.0]
        for i in range(1, N):
            up = (i >= 31 and bc[i - 1] and bc[i - 31] and bc[i - 1] / bc[i - 31] - 1 > 0)
            rs = [ret(close[b], i) for b in coins]; rs = [x for x in rs if x is not None]
            r = (sum(rs) / len(rs) if rs else 0) if up else 0.0
            e.append(e[-1] * (1 + r))
        return e

    years = sorted(set(d[:4] for d in dates))
    L = [f"# Multi-coin trend-following PORTFOLIO (MA{MA}, inv-vol, breadth-scaled, weekly)\n"]
    L.append(f"Binance daily {dates[0]}..{dates[-1]}, {len(coins)} coins. Survivorship: current survivors")
    L.append("-> absolute optimistic; judge relative shape + per-year + drawdown.\n")
    rows = [("trend_portfolio", eq), ("EW_buyhold", ew_bh()), ("BTC_gated_EW", btc_gated_ew()), ("BTC_buyhold", btc_bh())]
    L.append(f"{'strategy':>16} {'total%':>10} {'CAGR%':>7} {'MDD%':>6} {'Calmar':>7}")
    for nm, e in rows:
        m = metrics(e, dates)
        L.append(f"{nm:>16} {m[0]:>10.0f} {m[1]:>7.0f} {m[2]:>6.0f} {m[3]:>7.2f}")
    # per-year total return for trend_portfolio
    L.append("\n## trend_portfolio per-year total return %")
    L.append("  " + " ".join(f"{y[2:]:>6}" for y in years))
    L.append("  " + " ".join(f"{(by_year_eq[y][-1]-1)*100:>6.0f}" if y in by_year_eq else f"{'-':>6}" for y in years))
    report = "\n".join(L) + "\n"
    (args.output_dir / f"trend-portfolio-ma{MA}.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / f"trend-portfolio-ma{MA}.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
