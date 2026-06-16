#!/usr/bin/env python
"""Option A: does a whipsaw-controlled SHORT leg beat long/flat (cash)? The decider for
whether collecting perp data is worthwhile.

regime_criterion.py found the tension: reliable (few-flip) bear signals LAG and have
POSITIVE off-day returns (shorting them = shorting the bounce); only fast signals (ma50)
have negative off-day returns but they whipsaw. So this tests the ONLY remaining short
avenue: a FAST signal (BTC vs MA50) with WHIPSAW CONTROL (a band / hysteresis so the
state only flips when price crosses MA50 by more than +/-band%), and asks whether
LONG/SHORT beats LONG/FLAT after realistic cost + funding.

Position from BTC signal (regime is BTC-driven): +1 (long) when BTC>MA50*(1+band),
-1 (short) when BTC<MA50*(1-band), else hold previous (debounce). Applied to the EW
basket and to BTC-only. Costs: turnover per position change (taker-ish, one-way).
Funding (perp not yet collected) is PARAMETERIZED: net short carry/yr in {-15%,0,+10%}
(negative = funding costs the short). Daily Binance 2017-2026. Full-period + per-year +
flips + the key contrast long/short vs long/flat. ASCII output.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, sys
from pathlib import Path

TURN = 0.0007            # one-way turnover cost (liquid taker-ish)
BANDS = (0.0, 0.02, 0.05)
FUNDINGS = (-0.15, 0.0, 0.10)   # net annual short carry scenarios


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
        if p.exists():
            coins[s["base"]] = load_daily(p)
    dates = sorted(set(btc) & set().union(*[set(c) for c in coins.values()]))
    bc = [btc[d] for d in dates]
    N = len(dates)

    def sma(i, w):
        return sum(bc[i - w:i]) / w if i >= w else None
    def ew_ret(i):
        vals = []
        for c in coins.values():
            a = c.get(dates[i]); b = c.get(dates[i - 1])
            if a and b and b > 0:
                vals.append(a / b - 1)
        return sum(vals) / len(vals) if vals else 0.0
    def btc_ret(i):
        return bc[i] / bc[i - 1] - 1 if bc[i - 1] > 0 else 0.0

    ewr = [0.0] + [ew_ret(i) for i in range(1, N)]
    btr = [0.0] + [btc_ret(i) for i in range(1, N)]

    def positions(band, allow_short):
        """state from BTC vs MA50 with +/-band hysteresis; decision from i-1, applied to i."""
        pos = [0] * N; state = 0
        for i in range(1, N):
            s = sma(i, 50)  # uses bc[i-50..i-1] -> causal for day i
            if s is not None:
                px = bc[i - 1]
                if px > s * (1 + band):
                    state = 1
                elif px < s * (1 - band):
                    state = -1 if allow_short else 0
                # else hold previous state (debounce)
            pos[i] = state
        return pos

    def run(pos, r, funding_annual):
        fd = funding_annual / 365.0
        eq = [1.0]; flips = 0
        for i in range(1, N):
            chg = abs(pos[i] - pos[i - 1])
            if chg: flips += 1
            pnl = pos[i] * r[i] - TURN * chg
            if pos[i] == -1:
                pnl += fd            # short carry (>0 means receives)
            eq.append(eq[-1] * (1 + pnl))
        return eq, flips

    years = sorted(set(d[:4] for d in dates))
    def per_year(pos, r, funding_annual):
        fd = funding_annual / 365.0; out = {}
        for y in years:
            idx = [i for i in range(1, N) if dates[i][:4] == y]
            if len(idx) < 30: continue
            eq = [1.0]
            for i in idx:
                pnl = pos[i] * r[i] - TURN * abs(pos[i] - pos[i - 1]) + (fd if pos[i] == -1 else 0)
                eq.append(eq[-1] * (1 + pnl))
            out[y] = (eq[-1] - 1) * 100
        return out

    L = [f"# Whipsaw-controlled SHORT backtest ({dates[0]}..{dates[-1]}, EW {len(coins)} coins)\n"]
    L.append("Signal: BTC vs MA50 with +/-band hysteresis. long/flat = cash in downtrend;")
    L.append("long/short = short in confirmed downtrend. Cost 7bps/side turnover. Funding parameterized.\n")
    for asset, r in (("EW_basket", ewr), ("BTC_only", btr)):
        L.append(f"===== {asset} =====")
        L.append(f"  {'band':>5} {'mode':>10} {'fund/yr':>8} {'CAGR%':>7} {'MDD%':>6} {'Calmar':>7} {'flips':>6}")
        for band in BANDS:
            pf = positions(band, allow_short=False)
            ef, flf = run(pf, r, 0.0)
            mf = metrics(ef, dates)
            L.append(f"  {band*100:>4.0f}% {'long/flat':>10} {'n/a':>8} {mf[0]:>7.0f} {mf[1]:>6.0f} {mf[2]:>7.2f} {flf:>6}")
            for fund in FUNDINGS:
                ps = positions(band, allow_short=True)
                es, fls = run(ps, r, fund)
                ms = metrics(es, dates)
                L.append(f"  {band*100:>4.0f}% {'long/short':>10} {fund*100:>+7.0f}% {ms[0]:>7.0f} {ms[1]:>6.0f} {ms[2]:>7.2f} {fls:>6}")
        L.append("")
    # per-year: best long/flat (band 2%) vs long/short (band 2%, funding 0) on EW
    pf = positions(0.02, False); ps = positions(0.02, True)
    yf = per_year(pf, ewr, 0.0); ys = per_year(ps, ewr, 0.0)
    L.append("## Per-year total return %, EW, band 2% (does the SHORT leg rescue bear years?)")
    L.append("  " + "year".rjust(11) + " ".join(f"{y[2:]:>7}" for y in years))
    L.append("  " + "long/flat".rjust(11) + " ".join(f"{yf.get(y,0):>7.0f}" for y in years))
    L.append("  " + "long/short".rjust(11) + " ".join(f"{ys.get(y,0):>7.0f}" for y in years))
    L.append("\nVerdict: collecting perp is justified ONLY if long/short clearly beats long/flat")
    L.append("(higher Calmar AND bear years turned positive) at a REALISTIC funding (~0 to slightly")
    L.append("negative when shorting panics). If long/short <= long/flat, the short leg is a dead end.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "short-backtest.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "short-backtest.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
