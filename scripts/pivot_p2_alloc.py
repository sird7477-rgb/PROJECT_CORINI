#!/usr/bin/env python
"""Pivot P2: non-directional allocation / portfolio construction.

Daily, low-turnover portfolios over a liquid alt universe, compared to BTC buy-
hold and cash. Tests whether ALLOCATION (not directional alpha) gives a robust,
risk-adjusted improvement -- especially a BTC-trend DEFENSIVE overlay (hold only
when BTC's trend is up, else cash), which P1 suggested is where value lives in an
alt bear market. Strategies: BTC B&H; equal-weight (EW) B&H; EW weekly-rebalanced;
inverse-vol (risk-parity) weekly; EW-defensive (in-market only when BTC 30d>0).
Rebalance turnover costed at 20bps. Metrics: total return, maxDD, ann vol, Sharpe.
ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

COST = 0.002             # per unit turnover on rebalance
REBAL = 7                # rebalance every 7 days
VOL_LB = 20
UNIVERSE = ("ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW AVAX-KRW LINK-KRW DOT-KRW TRX-KRW POL-KRW "
            "ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW LTC-KRW BCH-KRW "
            "ETC-KRW XLM-KRW HBAR-KRW ALGO-KRW VET-KRW SAND-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW")


def daily_closes(path):
    out = {}
    d = None; last = None
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            day = r["timestamp_utc"][:10]
            last = float(r["close"])
            if day != d:
                d = day
            out[day] = last
    return out


def metrics(equity):
    if len(equity) < 2:
        return (0, 0, 0, 0)
    rets = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
    tot = equity[-1] / equity[0] - 1
    peak = equity[0]; mdd = 0.0
    for v in equity:
        peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    mu = sum(rets) / len(rets); sd = (sum((x - mu) ** 2 for x in rets) / max(1, len(rets) - 1)) ** 0.5
    ann_vol = sd * math.sqrt(365); sharpe = (mu / sd * math.sqrt(365)) if sd > 0 else 0
    return (tot * 100, mdd * 100, ann_vol * 100, sharpe)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    args = ap.parse_args()
    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    if not validate_artifact_manifest(args.manifest_path, validation_as_of=as_of).ready:
        print("artifact_not_ready"); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)

    coins = {}
    for sym in UNIVERSE.split():
        p = root / "features" / "1m" / f"{sym}.csv.gz"
        if p.exists():
            coins[sym] = daily_closes(p)
        print(f"{sym} loaded", flush=True)
    btc = daily_closes(root / "features" / "1m" / "BTC-KRW.csv.gz")

    dates = sorted(set().union(*[set(c.keys()) for c in coins.values()]))
    # daily simple returns per coin (close-to-close), aligned to dates
    def ret(sym, i):
        c = coins[sym]
        a = c.get(dates[i]); b = c.get(dates[i - 1])
        return (a / b - 1) if (a and b and b > 0) else None

    btc_close = [btc.get(d) for d in dates]
    def btc_mom(i):  # 30d trailing return through day i-1 (causal)
        if i - 31 < 0: return None
        a = btc_close[i - 1]; b = btc_close[i - 31]
        return (a / b - 1) if (a and b and b > 0) else None

    # trailing vol per coin for risk parity
    def vol(sym, i):
        rs = [ret(sym, j) for j in range(max(1, i - VOL_LB), i)]
        rs = [x for x in rs if x is not None]
        if len(rs) < 5: return None
        m = sum(rs) / len(rs); return (sum((x - m) ** 2 for x in rs) / len(rs)) ** 0.5 or None

    strategies = ("EW_BH", "EW_rebal", "RiskParity", "EW_defensive")
    eq = {s: [1.0] for s in strategies}
    eq_btc = [1.0]
    # weights state for B&H drift
    bh_w = None
    for i in range(1, len(dates)):
        avail = [s for s in coins if ret(s, i) is not None]
        if not avail:
            for s in strategies: eq[s].append(eq[s][-1])
            eq_btc.append(eq_btc[-1] * (1 + (btc_mom and 0)))
            continue
        # BTC benchmark
        rb = (btc_close[i] / btc_close[i - 1] - 1) if (btc_close[i] and btc_close[i - 1]) else 0.0
        eq_btc.append(eq_btc[-1] * (1 + rb))
        rebal_day = (i % REBAL == 0)
        # EW rebalanced
        rew = sum(ret(s, i) for s in avail) / len(avail)
        cost = COST if rebal_day else 0.0
        eq["EW_rebal"].append(eq["EW_rebal"][-1] * (1 + rew) * (1 - cost))
        # EW buy&hold (approx by EW daily too but no rebal cost; drift ignored for simplicity)
        eq["EW_BH"].append(eq["EW_BH"][-1] * (1 + rew))
        # risk parity (inverse vol)
        ws = []
        for s in avail:
            v = vol(s, i); ws.append((s, 1.0 / v if v else 0.0))
        tw = sum(w for _, w in ws) or 1.0
        rrp = sum(w / tw * ret(s, i) for s, w in ws)
        eq["RiskParity"].append(eq["RiskParity"][-1] * (1 + rrp) * (1 - (COST if rebal_day else 0)))
        # defensive: in market only if BTC 30d momentum > 0
        bm = btc_mom(i)
        in_mkt = (bm is not None and bm > 0)
        rdef = rew if in_mkt else 0.0
        eq["EW_defensive"].append(eq["EW_defensive"][-1] * (1 + rdef) * (1 - (COST if rebal_day and in_mkt else 0)))

    L = [f"# Pivot P2 -- allocation / non-directional ({len(coins)} coins, {len(dates)} days)\n"]
    L.append(f"{'strategy':>14} {'totalRet%':>10} {'maxDD%':>8} {'annVol%':>8} {'Sharpe':>7}")
    bt = metrics(eq_btc)
    L.append(f"{'BTC_BH':>14} {bt[0]:>10.1f} {bt[1]:>8.1f} {bt[2]:>8.1f} {bt[3]:>7.2f}")
    for s in strategies:
        m = metrics(eq[s])
        L.append(f"{s:>14} {m[0]:>10.1f} {m[1]:>8.1f} {m[2]:>8.1f} {m[3]:>7.2f}")
    L.append("\nNote: total over the full ~1y sample (an alt bear regime). Defensive overlay")
    L.append("goes to cash when BTC 30d momentum <= 0. Cash = 0 return (no yield modeled).")
    report = "\n".join(L) + "\n"
    (args.output_dir / "pivot-p2-alloc.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "pivot-p2-alloc.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
