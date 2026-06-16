#!/usr/bin/env python
"""A: funding carry + INTRADAY LIQUIDATION model (the tail daily data missed).

The realistic carry (Sharpe ~5) assumed the short perp is never force-closed. But intraday
SQUEEZES can liquidate a short before the daily close. Using perp 1m, compute per held
coin-day the max intraday up-move; a short at leverage L is liquidated if that exceeds ~1/L.
Report: (1) liquidation FREQUENCY on held carry coin-days at L=3/5/10, per year; (2) carry
equity for a CROSS-margined book (spot collateralizes short -> isolated liq avoided; baseline)
vs an ISOLATED short at leverage L (liq day costs the margin + re-entry). Tells whether the
carry survives the squeeze tail and at what leverage. ASCII.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

SIGW = 7; THR = 0.0; SWITCH = 0.0008
LEVS = (3, 5, 10)


def shards(root, instr, sym):
    d = root / "binance" / instr / "1m" / sym
    return sorted(d.glob(f"{sym}-1m-*.csv.gz")) if d.exists() else []


def perp_intraday_maxup(root, sym):
    """date -> max intraday up-move from PRIOR day's real close (squeeze magnitude)."""
    out = {}; cur = None; maxhi = 0.0; lastclose = None; prevclose = None
    for sh in shards(root, "perp", sym):
        with gzip.open(sh, "rt", encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh); next(rd, None)
            for c in rd:
                if c[15] == "false":
                    continue
                d = c[4][:10]; hi = float(c[7]); cl = float(c[9])
                if d != cur:
                    if cur is not None and prevclose and prevclose > 0:
                        out[cur] = maxhi / prevclose - 1.0
                    prevclose = lastclose      # close of the day just ended -> prior for new day
                    cur = d; maxhi = hi
                elif hi > maxhi:
                    maxhi = hi
                lastclose = cl
    if cur is not None and prevclose and prevclose > 0:
        out[cur] = maxhi / prevclose - 1.0
    return out


def load_daily(p):
    out = {}
    if not p.exists(): return out
    for r in csv.reader(gzip.open(p, "rt", encoding="utf-8", newline="")):
        if r[0] == "symbol" or r[15] == "false":
            continue
        out[r[4][:10]] = float(r[9])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    fdir = args.root / "binance" / "funding"
    fund = {}; spot = {}; perp = {}
    syms = [f.name[:-7] for f in sorted(fdir.glob("*.csv.gz"))]
    # mxup (perp-1m intraday max-up) is the expensive part -> cache/resume per coin
    mxup_cache = args.output_dir / "mxup_cache.json"
    mxup = json.loads(mxup_cache.read_text(encoding="utf-8")) if mxup_cache.exists() else {}
    for ni, sym in enumerate(syms, 1):
        if sym not in mxup:
            mxup[sym] = perp_intraday_maxup(args.root, sym)
            mxup_cache.write_text(json.dumps(mxup), encoding="utf-8")   # save after each coin (resumable)
            print(f"  mxup {ni}/{len(syms)} {sym}", flush=True)
    for sym in syms:
        sp = load_daily(args.root / "binance" / "spot" / "1d" / f"{sym}.csv.gz")
        pp = load_daily(args.root / "binance" / "perp" / "1d" / f"{sym}.csv.gz")
        if not sp or not pp:
            continue
        acc = defaultdict(float)
        for r in csv.reader(gzip.open(fdir / f"{sym}.csv.gz", "rt", encoding="utf-8", newline="")):
            if r[0] == "symbol": continue
            acc[r[2][:10]] += float(r[3])
        fund[sym] = dict(acc); spot[sym] = sp; perp[sym] = pp
    dates = sorted(set().union(*[set(v) for v in fund.values()]))
    di = {d: i for i, d in enumerate(dates)}

    def sret(s, d):
        i = di[d]; a = spot[s].get(d); b = spot[s].get(dates[i - 1]) if i else None
        return (a / b - 1) if (a and b and b > 0) else None
    def pret(s, d):
        i = di[d]; a = perp[s].get(d); b = perp[s].get(dates[i - 1]) if i else None
        return (a / b - 1) if (a and b and b > 0) else None
    def trail(s, d):
        i = di[d]
        if i < SIGW: return None
        v = [fund[s].get(dates[j]) for j in range(i - SIGW, i)]; v = [x for x in v if x is not None]
        return sum(v) / len(v) if v else None

    # liquidation frequency on held coin-days
    liqcnt = {L: 0 for L in LEVS}; held = 0; byyear_liq = {L: defaultdict(lambda: [0, 0]) for L in LEVS}
    eq = {"crossmargin": [1.0]}; eq.update({f"isolated_L{L}": [1.0] for L in LEVS})
    in_carry = set()
    for d in dates[1:]:
        sel = [s for s in fund if d in fund[s] and trail(s, d) is not None and trail(s, d) > THR
               and sret(s, d) is not None and pret(s, d) is not None]
        if not sel:
            for k in eq: eq[k].append(eq[k][-1])
            in_carry = set(); continue
        switches = len(set(sel) ^ in_carry); in_carry = set(sel); sw = SWITCH * switches / len(sel)
        funding = sum(fund[s][d] for s in sel) / len(sel)
        basis = sum(sret(s, d) - pret(s, d) for s in sel) / len(sel)
        base_day = funding + basis - sw
        eq["crossmargin"].append(eq["crossmargin"][-1] * (1 + base_day))
        for L in LEVS:
            thr = 1.0 / L
            liq_loss = 0.0; nliq = 0
            for s in sel:
                up = mxup.get(s, {}).get(d)
                held_inc = 1
                if up is not None and up >= thr:
                    nliq += 1; liqcnt[L] += 1
                byyear_liq[L][d[:4]][0] += held_inc
            if nliq:
                byyear_liq[L][d[:4]][1] += nliq
            # isolated: each liquidated coin loses its posted margin (1/L) + re-entry switch; spot leg gain not credited to the futures margin acct (conservative)
            frac_liq = nliq / len(sel)
            iso_day = base_day - frac_liq * (1.0 / L + SWITCH)
            eq[f"isolated_L{L}"].append(eq[f"isolated_L{L}"][-1] * (1 + iso_day))
        held += len(sel)

    def stats(e):
        yrs = max((datetime.date.fromisoformat(dates[-1]) - datetime.date.fromisoformat(dates[1])).days / 365.0, 0.1)
        cagr = (e[-1] / e[0]) ** (1 / yrs) - 1 if e[-1] > 0 else -1
        peak = e[0]; mdd = 0
        for v in e:
            peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
        rets = [e[i] / e[i - 1] - 1 for i in range(1, len(e))]
        mu = sum(rets) / len(rets); sd = (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5
        return cagr * 100, mdd * 100, (mu / sd * math.sqrt(365) if sd > 0 else 0), (e[-1] - 1) * 100

    L = [f"# A: funding carry + intraday liquidation (perp 1m, {dates[1]}..{dates[-1]}, {len(fund)} coins)\n"]
    L.append(f"held coin-days: {held}. Liquidation freq (short squeezed >1/L intraday) on held days:")
    for lev in LEVS:
        L.append(f"  L={lev} (liq if perp intraday up>{100.0/lev:.0f}%): {liqcnt[lev]} events = {100*liqcnt[lev]/held:.2f}% of held coin-days")
    L.append(f"\n{'book':>16} {'CAGR%':>7} {'MDD%':>6} {'Sharpe':>7} {'total%':>8}")
    for k in ["crossmargin"] + [f"isolated_L{lev}" for lev in LEVS]:
        c, m, sh, t = stats(eq[k])
        L.append(f"{k:>16} {c:>7.1f} {m:>6.1f} {sh:>7.2f} {t:>8.0f}")
    L.append("\nRead: crossmargin (spot collateralizes the short) avoids isolated liquidation -> the")
    L.append("Sharpe~5 carry roughly holds. isolated_L shows how leverage + squeezes erode it: higher")
    L.append("leverage = frequent liquidations = the carry degrades/blows up. Deployable form needs")
    L.append("cross/portfolio margin (low leverage), which caps capital efficiency. (Venue access still blocks KR retail.)")
    report = "\n".join(L) + "\n"
    (args.output_dir / "funding-carry-liq.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "funding-carry-liq.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
