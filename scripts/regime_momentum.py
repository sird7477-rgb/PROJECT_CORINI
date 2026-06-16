#!/usr/bin/env python
"""Direction 3: regime-conditional momentum/trend (daily), gated to BTC trend.

P1 tested daily momentum/trend UNCONDITIONALLY over one ~1y alt-bear sample and found
sign-flips OOS. But momentum is designed to lose in chop/bear and pay in trends. The
panel's point: the unconditional test averages the BTC-up and BTC-down regimes
together. This segments daily forward NET returns by the BTC 30d trend sign at entry,
so we can see whether trend/momentum is positive specifically in the BTC-UP regime
(which the defensive overlay would gate to). Daily bars are robust to the 1m gap-fill
(daily-close staleness ~0). Signals: TS momentum (30d), trend (price vs MA50). Forward
7d NET (cost negligible daily). Reported separately for btc_up vs btc_down regimes,
with a chronological train/test split within each regime. ASCII.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

COST = 0.002
HOLD = 7


def resample_daily(path):
    days = []; cur = None; d = None
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            day = r["timestamp_utc"][:10]
            o = float(r["open"]); hi = float(r["high"]); lo = float(r["low"]); c = float(r["close"])
            if day != d:
                if cur: days.append(cur)
                d = day; cur = [day, o, hi, lo, c]
            else:
                if hi > cur[2]: cur[2] = hi
                if lo < cur[3]: cur[3] = lo
                cur[4] = c
    if cur: days.append(cur)
    return days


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

    files = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz"))
    # BTC daily for regime
    btc_days = resample_daily(root / "features" / "1m" / "BTC-KRW.csv.gz")
    btc_close = {d[0]: d[4] for d in btc_days}
    btc_dates = [d[0] for d in btc_days]
    btc_idx = {d: i for i, d in enumerate(btc_dates)}
    def btc_up(date):   # BTC 30d trailing trend > 0 (causal, through prior day)
        i = btc_idx.get(date)
        if i is None or i < 31: return None
        a = btc_close[btc_dates[i - 1]]; b = btc_close[btc_dates[i - 31]]
        return (a / b - 1) > 0 if b > 0 else None

    # accumulate: regime -> signal -> split -> [n, sum, npos]
    agg = defaultdict(lambda: defaultdict(lambda: {"train": [0, 0.0, 0], "test": [0, 0.0, 0]}))
    all_dates = set()
    recs = []
    for ni, sym in enumerate(files, 1):
        days = resample_daily(root / "features" / "1m" / f"{sym}.csv.gz")
        if len(days) < 70:
            continue
        closes = [x[4] for x in days]; opens = [x[1] for x in days]; dts = [x[0] for x in days]
        Nn = len(days)
        for t in range(50, Nn - HOLD - 1):
            c = closes[t]
            if c <= 0 or closes[t - 30] <= 0 or opens[t + 1] <= 0:
                continue
            mom30 = c / closes[t - 30] - 1.0
            ma50 = sum(closes[t - 49:t + 1]) / 50.0
            above = c > ma50 if ma50 > 0 else False
            y = opens[t + 1 + HOLD] / opens[t + 1] - 1.0 - COST
            recs.append((dts[t], mom30, above, y))
            all_dates.add(dts[t])
        print(f"[{ni}/{len(files)}] {sym}", flush=True)

    ds = sorted(all_dates)
    split = ds[int(len(ds) * 0.6)] if ds else "9999"
    for date, mom30, above, y in recs:
        up = btc_up(date)
        if up is None:
            continue
        reg = "btc_up" if up else "btc_down"
        sp = "train" if date <= split else "test"
        sig_mom = "mom_pos" if mom30 > 0 else "mom_neg"
        sig_trend = "above_ma50" if above else "below_ma50"
        for sig in (sig_mom, sig_trend):
            c = agg[reg][sig][sp]; c[0] += 1; c[1] += y
            if y > 0: c[2] += 1

    L = ["# Regime-conditional daily momentum/trend (forward 7d NET, gated by BTC 30d trend)\n"]
    L.append("Question: is trend/momentum positive in the BTC-UP regime even though it's flat unconditionally?\n")
    for reg in ("btc_up", "btc_down"):
        L.append(f"===== regime: {reg} =====")
        for sig in ("mom_pos", "mom_neg", "above_ma50", "below_ma50"):
            tr = agg[reg][sig]["train"]; te = agg[reg][sig]["test"]
            def f(c): return f"{c[1]/c[0]*100:+.3f}% win{100*c[2]/c[0]:.0f}% n={c[0]}" if c[0] else "n=0"
            L.append(f"  {sig:<12} train {f(tr):<28} test {f(te)}")
        L.append("")
    L.append("Deployable only if a signal is positive AND same-sign train&test within btc_up.")
    L.append("Note: btc_up days are scarce in this bear sample -- small n is itself the finding.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "regime-momentum.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "regime-momentum.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
