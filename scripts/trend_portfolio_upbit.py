#!/usr/bin/env python
"""Run the proper trend-following portfolio on the REAL venue: Upbit 1m backdata.

Same strategy as trend_portfolio.py (per-coin long/flat on own MA, inverse-vol weights,
TOTAL exposure scaled by breadth so it de-risks to cash in broad bears, weekly rebal,
20bps cost), but on our actual Upbit 257-coin data resampled 1m->daily using REAL prints
only (gap_filled_bar=false & volume>0). This tests whether the Binance-daily result
transfers to the deployment venue, in the actual 2025-06..2026-06 (alt-bear) period.
NOTE: only ~1 year, a BEAR -> this mainly tests bear PRESERVATION, not full-cycle. EW
buy-hold and BTC-KRW are benchmarks. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

COST = 0.002
REBAL = 7
VOL_LB = 30
MA = 50


def resample_daily_real(path):
    """1m -> daily close using only real prints (gap_filled_bar=false & volume>0)."""
    out = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if str(r.get("gap_filled_bar")).lower() == "true":
                continue
            if float(r.get("volume") or 0) <= 0:
                continue
            out[r["timestamp_utc"][:10]] = float(r["close"])
    return out


def mdd(eq):
    peak = eq[0]; m = 0.0
    for v in eq:
        peak = max(peak, v); m = max(m, (peak - v) / peak if peak > 0 else 0)
    return m * 100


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

    syms = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                  if p.startswith("features/1m/") and p.endswith(".csv.gz"))
    coins = {}
    for n, s in enumerate(syms, 1):
        c = resample_daily_real(root / "features" / "1m" / f"{s}.csv.gz")
        if len(c) >= 120:
            coins[s] = c
        if n % 50 == 0:
            print(f"loaded {n}/{len(syms)}", flush=True)
    btc = coins.get("BTC-KRW", {})
    dates = sorted(set().union(*[set(c) for c in coins.values()]))
    N = len(dates)
    print(f"coins={len(coins)} days={N} ({dates[0]}..{dates[-1]})", flush=True)
    close = {b: [c.get(d) for d in dates] for b, c in coins.items()}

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
        return (sum((x - m) ** 2 for x in rs) / len(rs)) ** 0.5 or None

    eq = [1.0]; w_prev = {}
    for i in range(1, N):
        if (i % REBAL == 1) or not w_prev:
            avail = [b for b in coins if close[b][i - 1] is not None]
            intrend = [b for b in avail if ma_ok(close[b], i, MA)]
            raw = {}
            for b in intrend:
                v = vol(close[b], i)
                if v: raw[b] = 1.0 / v
            sw = sum(raw.values())
            part = (len(intrend) / len(avail)) if avail else 0.0
            w_new = {b: (raw[b] / sw) * part for b in raw} if sw > 0 else {}
            turn = sum(abs(w_new.get(b, 0) - w_prev.get(b, 0)) for b in set(w_new) | set(w_prev))
            cost = COST * turn; w_prev = w_new
        else:
            cost = 0.0
        pr = sum(w * ret(close[b], i) for b, w in w_prev.items() if ret(close[b], i) is not None)
        eq.append(eq[-1] * (1 + pr) * (1 - cost))

    ew = [1.0]; btce = [1.0]
    for i in range(1, N):
        rs = [ret(close[b], i) for b in coins]; rs = [x for x in rs if x is not None]
        ew.append(ew[-1] * (1 + (sum(rs) / len(rs) if rs else 0)))
        rb = ret(close["BTC-KRW"], i) if "BTC-KRW" in close else None
        btce.append(btce[-1] * (1 + (rb or 0)))

    L = [f"# Trend portfolio on REAL Upbit data (1m->daily real prints, {dates[0]}..{dates[-1]})\n"]
    L.append(f"{len(coins)} coins, {N} days (~{N/365:.1f}y, alt BEAR). MA{MA}, inv-vol, breadth-scaled, weekly, 20bps.")
    L.append("Tests venue transfer + bear preservation (not full-cycle -- only 1 bear year).\n")
    L.append(f"{'strategy':>16} {'finalRet%':>10} {'maxDD%':>8}")
    for nm, e in [("trend_portfolio", eq), ("EW_buyhold", ew), ("BTC_KRW_buyhold", btce)]:
        L.append(f"{nm:>16} {(e[-1]-1)*100:>10.1f} {mdd(e):>8.1f}")
    # avg exposure of trend portfolio (how much in cash during the bear)
    L.append(f"\nfinal trend exposure last rebal: {sum(w_prev.values())*100:.0f}% invested ({len(w_prev)} coins)")
    L.append("Read: in a relentless alt-bear, success = far smaller loss than EW buy-hold via")
    L.append("breadth de-risking to cash. Profit is not expected long-only in a bear; preservation is.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "trend-portfolio-upbit.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "trend-portfolio-upbit.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
