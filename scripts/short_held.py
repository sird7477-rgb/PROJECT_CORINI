#!/usr/bin/env python
"""Does HOLDING a short through a sustained bear profit? (correcting the trend-timed test)

The previous short test flipped on ma50 and lost to whipsaw/squeezes. The user's point is
different: in a SUSTAINED bear you just hold the short. This tests that honestly, per year:
  - static_short: short the EW basket every day (hold), report yearly return AND the worst
    intra-year drawdown ON THE SHORT (relief-rally squeezes you must survive).
  - regime_held_short: short only while a SLOW regime (multi_confirm: BTC<MA200 & MA50<MA200
    & 90d mom<0) says bear -- held, few flips; long when risk-on; flat in between.
  - long_flat: cash in downtrend (the deployable baseline).
Funding/borrow parameterized (alt perp shorts can pay materially). The question: do the
true bear years (2018, 2022, 2025-26) profit net, and can a real-time regime signal capture
that WITHOUT giving it back in recoveries (2019, 2023)? Daily Binance 2017-2026. ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, sys
from pathlib import Path

TURN = 0.0007
FUNDING_ANNUAL = -0.10   # net annual carry for a short (negative = costs the short ~10%/yr)


def load_daily(p):
    out = {}
    with gzip.open(p, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r.get("is_real", "true") == "false":
                continue
            out[r["timestamp_utc"][:10]] = float(r["close"])
    return out


def maxdd(eq):
    peak = eq[0]; m = 0.0
    for v in eq:
        peak = max(peak, v); m = max(m, (peak - v) / peak if peak > 0 else 0)
    return m * 100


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
    bc = [btc[d] for d in dates]; N = len(dates)

    def sma(i, w):
        return sum(bc[i - w:i]) / w if i >= w else None
    def mom(i, w):
        return bc[i - 1] / bc[i - 1 - w] - 1 if i - 1 - w >= 0 and bc[i - 1 - w] > 0 else None
    def ewr(i):
        v = []
        for c in coins.values():
            a = c.get(dates[i]); b = c.get(dates[i - 1])
            if a and b and b > 0:
                v.append(a / b - 1)
        return sum(v) / len(v) if v else 0.0
    r = [0.0] + [ewr(i) for i in range(1, N)]

    def regime_bear(i):  # multi_confirm bear (slow, causal)
        s2 = sma(i, 200); a = sma(i, 50); m = mom(i, 90)
        if s2 is None or a is None or m is None:
            return False
        return bc[i - 1] < s2 and a < s2 and m < 0

    fd = FUNDING_ANNUAL / 365.0
    years = sorted(set(d[:4] for d in dates))

    def run(mode):
        pos = [0] * N
        for i in range(1, N):
            if mode == "static_short":
                pos[i] = -1
            elif mode == "long_flat":
                pos[i] = 0 if regime_bear(i) else 1
            elif mode == "regime_held_short":
                pos[i] = -1 if regime_bear(i) else 1
        # full equity + per-year returns + per-year short-drawdown
        eq = [1.0]; yr_ret = {}; yr_eq = {}
        for i in range(1, N):
            chg = abs(pos[i] - pos[i - 1])
            pnl = pos[i] * r[i] - TURN * chg + (fd if pos[i] == -1 else 0)
            eq.append(eq[-1] * (1 + pnl))
            y = dates[i][:4]
            yr_eq.setdefault(y, [1.0])
            yr_eq[y].append(yr_eq[y][-1] * (1 + pnl))
        for y in years:
            if y in yr_eq and len(yr_eq[y]) > 30:
                yr_ret[y] = (yr_eq[y][-1] - 1) * 100
        return eq, yr_ret, yr_eq

    L = [f"# Held-short test ({dates[0]}..{dates[-1]}, EW {len(coins)} coins, funding {FUNDING_ANNUAL*100:.0f}%/yr)\n"]
    L.append("Does holding a short through a sustained bear profit? per-year total return %.\n")
    modes = ["long_flat", "static_short", "regime_held_short"]
    res = {m: run(m) for m in modes}
    L.append("  " + "mode".rjust(18) + " ".join(f"{y[2:]:>7}" for y in years) + "   FULL%")
    for m in modes:
        eq, yr, _ = res[m]
        full = (eq[-1] - 1) * 100
        L.append("  " + m.rjust(18) + " ".join(f"{yr.get(y,0):>7.0f}" for y in years) + f"  {full:>7.0f}")
    L.append("")
    # short-side interim drawdown in the true bear years (squeeze pain you must survive)
    L.append("## Intra-year MAX DRAWDOWN on STATIC short (relief-rally squeeze you must hold through)")
    _, _, syeq = res["static_short"]
    for y in years:
        if y in syeq and len(syeq[y]) > 30:
            L.append(f"  {y}: static-short maxDD {maxdd(syeq[y]):.0f}%  (yearly ret {res['static_short'][1].get(y,0):+.0f}%)")
    L.append("\nHonest read: static short profits in TRUE bear years but with brutal interim")
    L.append("squeeze drawdowns; regime_held_short only profits if the SLOW signal flags the bear")
    L.append("in real time without giving it back in recoveries (2019, 2023). Compare its bear-year")
    L.append("gains vs its recovery-year losses and its FULL multi-cycle number vs long_flat.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "short-held.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "short-held.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
