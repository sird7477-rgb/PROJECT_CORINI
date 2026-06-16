#!/usr/bin/env python
"""Multi-cycle validation of BEAR/REGIME-detection criteria (the prerequisite for
allowing a short leg). Uses Binance daily 2017-2026 (8.5y, multiple cycles).

For each candidate criterion (computed CAUSALLY on BTC daily -- decision from close
through day i-1, applied to day i), we report across the full history and per calendar
year:
  - whipsaw flips (fewer = more reliable; critical if we will SHORT on the signal),
  - % time risk-on,
  - long/flat EW-basket strategy (hold basket when risk-on else cash) Calmar vs buy-hold,
  - the SHORT justification: mean daily EW return when the criterion says RISK-OFF
    (if strongly negative, shorting in those windows would profit),
  - block-bootstrap Calmar CI (single-path uncertainty).
Criteria: trailing momentum (30/60/90d), price vs MA(50/100/200), MA50-vs-MA200
dead-cross, drawdown-from-1y-high, and a multi-confirm ensemble. Daily bars (robust to
intraday gaps). 20bps rebalance/switch cost. ASCII output.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, random, sys
from pathlib import Path

COST = 0.002


def load_daily(p):
    out = {}
    with gzip.open(p, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("is_real", "true") == "false":
                continue
            out[r["timestamp_utc"][:10]] = float(r["close"])
    return out


def metrics(eq, dates):
    if len(eq) < 3:
        return (0.0, 0.0, 0.0)
    yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[0])).days / 365.0, 0.1)
    cagr = (eq[-1] / eq[0]) ** (1 / yrs) - 1 if eq[-1] > 0 else -1.0
    peak = eq[0]; mdd = 0.0
    for v in eq:
        peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    return (cagr * 100, mdd * 100, (cagr / mdd if mdd > 0 else 0.0))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    btc = load_daily(d1 / "BTCUSDT.csv.gz")
    coins = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if p.exists() and s["binance_spot"] != "BTCUSDT":
            coins[s["base"]] = load_daily(p)
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    bc = [btc[d] for d in dates]
    N = len(dates)
    print(f"dates {dates[0]}..{dates[-1]} N={N} coins={len(coins)}", flush=True)

    def sma(i, w):
        if i < w: return None
        s = sum(bc[i - w:i])
        return s / w
    def mom(i, w):
        if i < w: return None
        return bc[i - 1] / bc[i - 1 - w] - 1 if i - 1 - w >= 0 and bc[i - 1 - w] > 0 else None
    def dd_from_high(i, w=365):
        if i < 2: return 0.0
        hh = max(bc[max(0, i - w):i])
        return (bc[i - 1] / hh - 1) if hh > 0 else 0.0

    # risk_on[i] decided from data through i-1 (causal), applied to day-i return
    def make(crit):
        ro = [False] * N
        for i in range(1, N):
            if crit == "mom30": v = mom(i, 30); ro[i] = (v is not None and v > 0)
            elif crit == "mom60": v = mom(i, 60); ro[i] = (v is not None and v > 0)
            elif crit == "mom90": v = mom(i, 90); ro[i] = (v is not None and v > 0)
            elif crit == "ma50": s = sma(i, 50); ro[i] = (s is not None and bc[i - 1] > s)
            elif crit == "ma100": s = sma(i, 100); ro[i] = (s is not None and bc[i - 1] > s)
            elif crit == "ma200": s = sma(i, 200); ro[i] = (s is not None and bc[i - 1] > s)
            elif crit == "dead_cross":
                a, b = sma(i, 50), sma(i, 200); ro[i] = (a is not None and b is not None and a > b)
            elif crit == "dd20": ro[i] = (dd_from_high(i) > -0.20)
            elif crit == "multi_confirm":
                s2 = sma(i, 200); a = sma(i, 50); v = mom(i, 90)
                ro[i] = (s2 is not None and a is not None and v is not None
                         and bc[i - 1] > s2 and a > s2 and v > 0)
        return ro

    def ew_ret(i):
        vals = []
        for c in coins.values():
            a = c.get(dates[i]); b = c.get(dates[i - 1])
            if a and b and b > 0:
                vals.append(a / b - 1)
        return sum(vals) / len(vals) if vals else 0.0

    ewr = [0.0] + [ew_ret(i) for i in range(1, N)]
    crits = ["mom30", "mom60", "mom90", "ma50", "ma100", "ma200", "dead_cross", "dd20", "multi_confirm"]

    # buy-hold EW equity + per-year
    def equity(ro):
        eq = [1.0]
        for i in range(1, N):
            r = ewr[i] if (ro is None or ro[i]) else 0.0
            switch = (ro is not None and i > 1 and ro[i] != ro[i - 1])
            eq.append(eq[-1] * (1 + r) * (1 - (COST if switch else 0)))
        return eq

    years = sorted(set(d[:4] for d in dates))
    def per_year_calmar(ro):
        out = {}
        for y in years:
            idx = [i for i in range(1, N) if dates[i][:4] == y]
            if len(idx) < 30: continue
            eq = [1.0]
            for i in idx:
                r = ewr[i] if (ro is None or ro[i]) else 0.0
                eq.append(eq[-1] * (1 + r))
            sub = [dates[idx[0]]] + [dates[i] for i in idx]
            out[y] = metrics(eq, sub)[2]
        return out

    rng = random.Random(7)
    def boot_calmar(ro):
        rets = []
        for i in range(1, N):
            rets.append(ewr[i] if (ro is None or ro[i]) else 0.0)
        n = len(rets); cals = []
        for _ in range(300):
            out = []
            while len(out) < n:
                s = rng.randint(0, n - 21); out.extend(rets[s:s + 21])
            eq = [1.0]
            for r in out[:n]: eq.append(eq[-1] * (1 + r))
            cals.append(metrics(eq, dates[:n + 1])[2])
        cals.sort()
        return cals[int(0.05 * len(cals))], cals[len(cals) // 2], cals[int(0.95 * len(cals))]

    bh = metrics(equity(None), dates)
    L = [f"# Bear/regime-criterion multi-cycle validation (Binance daily {dates[0]}..{dates[-1]})\n"]
    L.append(f"EW buy-hold baseline: CAGR {bh[0]:+.0f}% MDD {bh[1]:.0f}% Calmar {bh[2]:.2f}\n")
    L.append(f"{'criterion':>14} {'flips':>6} {'%on':>5} {'CAGR%':>7} {'MDD%':>6} {'Calmar':>7} {'boot5/50/95':>16} {'offDayRet%':>10}")
    rows_year = {}
    for crit in crits:
        ro = make(crit)
        flips = sum(1 for i in range(2, N) if ro[i] != ro[i - 1])
        pct_on = 100 * sum(ro) / N
        m = metrics(equity(ro), dates)
        lo, md, hi = boot_calmar(ro)
        # short justification: mean EW daily return on risk-OFF days
        off = [ewr[i] for i in range(1, N) if not ro[i]]
        off_mean = (sum(off) / len(off) * 100) if off else 0.0
        L.append(f"{crit:>14} {flips:>6} {pct_on:>5.0f} {m[0]:>7.0f} {m[1]:>6.0f} {m[2]:>7.2f} "
                 f"{lo:>4.1f}/{md:.1f}/{hi:.1f}  {off_mean:>+10.3f}")
        rows_year[crit] = per_year_calmar(ro)

    L.append("\n## Per-year Calmar (long/flat EW under each criterion)")
    L.append("  " + "year ".rjust(14) + " ".join(f"{y[2:]:>6}" for y in years))
    L.append(f"  {'buyhold':>12} " + " ".join(f"{per_year_calmar(None).get(y,0):>6.2f}" for y in years))
    for crit in crits:
        L.append(f"  {crit:>12} " + " ".join(f"{rows_year[crit].get(y,0):>6.2f}" for y in years))

    L.append("\nRead: a GOOD short-enabling criterion has (a) FEW flips (won't whipsaw a short),")
    L.append("(b) Calmar > buy-hold across MOST years with bootstrap CI above buy-hold, and")
    L.append("(c) clearly NEGATIVE offDayRet% (when it says risk-off, the market really falls ->")
    L.append("shorting those windows profits). multi_confirm should trade reliability for lag.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "regime-criterion.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "regime-criterion.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
