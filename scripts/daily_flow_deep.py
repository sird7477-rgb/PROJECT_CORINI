#!/usr/bin/env python
"""Deepen the first OOS-stable signal: daily cross-sectional taker-flow (high-flow fades).

daily_flow.py found high-TBR_z coins underperform low-TBR_z coins, OOS-sign-stable and
distinct from momentum. This pressure-tests it:
  1. LONG-ONLY feasibility: bottom-decile (LOW flow) vs EW-basket excess -- is the
     profitable side capturable WITHOUT shorting? (the short leg needs perp + alt borrow.)
  2. WALK-FORWARD: 5 contiguous folds; is the long-short spread same-signed across folds
     (not just one split)?
  3. SHORT-COST realism: net the market-neutral long-short of an alt borrow/short cost
     swept at 0 / 10 / 30 / 50 %/yr (alt perp shorts are expensive).
Daily Binance 2017-2026, 20bps trading cost, per-coin TBR_z(30d). ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from pathlib import Path

COST = 0.002
HZ = (1, 3, 5)
NFOLD = 5


def load(p):
    rows = []
    for r in csv.DictReader(gzip.open(p, "rt", encoding="utf-8")):
        if r.get("is_real", "true") == "false":
            continue
        qv = float(r["quote_volume"]); tb = float(r["taker_buy_quote"])
        rows.append((r["timestamp_utc"][:10], float(r["close"]), (tb / qv) if qv > 0 else 0.5))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    d1 = args.root / "binance" / "spot" / "1d"
    uni = json.loads((args.root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))
    close = {}; tbr = {}
    for s in uni["symbols"]:
        p = d1 / f"{s['binance_spot']}.csv.gz"
        if not p.exists():
            continue
        rows = load(p); b = s["base"]
        close[b] = {d: c for d, c, _ in rows}; tbr[b] = {d: t for d, _, t in rows}
    dates = sorted(set().union(*[set(c) for c in close.values()]))
    di = {d: i for i, d in enumerate(dates)}
    Nd = len(dates)

    def tbrz(b, d):
        i = di[d]
        if i < 30: return None
        hist = [tbr[b].get(dates[j]) for j in range(i - 30, i)]; hist = [x for x in hist if x is not None]
        if len(hist) < 20: return None
        m = sum(hist) / len(hist); sd = (sum((x - m) ** 2 for x in hist) / len(hist)) ** 0.5
        cur = tbr[b].get(d)
        return ((cur - m) / sd) if (cur is not None and sd > 0) else None
    def fwd(b, d, h):
        i = di[d]
        a = close[b].get(dates[i + h]) if i + h < Nd else None; e = close[b].get(d)
        return (a / e - 1) if (a and e and e > 0) else None

    # collect per-date deciles for h=1 (primary)
    rows_by_date = {}
    for d in dates:
        row = []
        for b in close:
            z = tbrz(b, d); f = fwd(b, d, 1)
            if z is not None and f is not None:
                row.append((b, z, f))
        if len(row) >= 20:
            row.sort(key=lambda x: x[1])
            rows_by_date[d] = row

    L = ["# Daily cross-sectional taker-flow -- deepened (Binance 2017-2026, h=1, 20bps)\n"]

    # 1) long-only LOW-flow (bottom decile) vs xmean, by half
    L.append("## 1) LONG-ONLY feasibility: bottom-decile (LOW flow) vs universe mean, excess/reb")
    SPLIT = dates[int(Nd * 0.6)]
    for half in ("train", "test"):
        n = 0; lo = 0.0; hicheck = 0.0
        for d, row in rows_by_date.items():
            if (d < SPLIT) != (half == "train"):
                continue
            k = max(1, len(row) // 10)
            low = row[:k]; high = row[-k:]
            xm = sum(x[2] for x in row) / len(row)
            lo += (sum(x[2] for x in low) / k - xm) - COST
            hicheck += (sum(x[2] for x in high) / k - xm) - COST
            n += 1
        if n:
            L.append(f"  {half}: LONG low-flow {lo/n*100:+.4f}%/reb (after 20bps) | (ref) long high-flow {hicheck/n*100:+.4f}%")

    # 2) walk-forward 5 folds: long-short spread sign per fold
    L.append("\n## 2) WALK-FORWARD long-short (top-bottom decile) spread per fold (after 20bps x2)")
    fold_dates = [d for d in dates if d in rows_by_date]
    fl = len(fold_dates) // NFOLD
    for f in range(NFOLD):
        seg = set(fold_dates[f * fl:(f + 1) * fl])
        n = 0; ls = 0.0
        for d in seg:
            row = rows_by_date[d]; k = max(1, len(row) // 10)
            hm = sum(x[2] for x in row[-k:]) / k; lm = sum(x[2] for x in row[:k]) / k
            ls += (lm - hm) - 2 * COST  # LONG low - SHORT high (the profitable orientation)
            n += 1
        L.append(f"  fold{f} ({fold_dates[f*fl][:7]}..): long-low/short-high {ls/n*100:+.4f}%/reb (n={n})")

    # 3) short-cost realism on the market-neutral long-short
    L.append("\n## 3) Market-neutral (long low / short high) net of ALT SHORT/BORROW cost")
    n = 0; gross = 0.0
    for d, row in rows_by_date.items():
        k = max(1, len(row) // 10)
        hm = sum(x[2] for x in row[-k:]) / k; lm = sum(x[2] for x in row[:k]) / k
        gross += (lm - hm) - 2 * COST; n += 1
    gross_reb = gross / n
    reb_per_yr = 365  # h=1 daily
    for borrow in (0.0, 0.10, 0.30, 0.50):
        net_reb = gross_reb - borrow / reb_per_yr   # borrow charged on the short leg per day
        L.append(f"  borrow {borrow*100:>3.0f}%/yr: net {net_reb*100:+.4f}%/reb -> ~{net_reb*reb_per_yr*100:+.1f}%/yr (n={n} rebs)")

    L.append("\nVerdict: deployable LONG-ONLY only if bottom-decile excess is clearly >0 OOS;")
    L.append("else the edge needs shorting, which alt borrow cost (often 20-50%/yr) may erase.")
    L.append("Walk-forward folds must be same-signed to trust it beyond one split.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "daily-flow-deep.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "daily-flow-deep.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
