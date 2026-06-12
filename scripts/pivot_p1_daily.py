#!/usr/bin/env python
"""Pivot P1: longer-horizon (daily) edge sweep.

Resample 1m -> daily bars per coin, then measure forward NET returns (enter next
day's open, exit h days later, minus 20bps round trip -- negligible at this
horizon) conditional on daily signals: (A) time-series momentum, (B) trend (price
vs MA), (C) mean-reversion (drawdown from 30d high), (D) CROSS-SECTIONAL momentum
(rank coins by past return, top vs bottom decile). Chronological train/test OOS
split. The cost wall that killed intraday is negligible here; the question is
whether daily crypto has an exploitable, OOS-stable edge. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, statistics, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

COST = 0.002            # round-trip; daily strategies trade rarely so this is tiny
HORIZONS = (1, 3, 7)


def resample_daily(path):
    """Stream a 1m shard -> ordered list of (date, open, high, low, close)."""
    days = []
    cur = None; d = None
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
    # records: per coin list of dicts {date, c, o, fwd{h}, mom30, mom7, ddown, ma50rel}
    panel = {}     # date -> list of (coin, mom30, fwd7)
    rows = []      # flat single-coin records for TS/trend/MR studies
    dates_all = set()
    for n, sym in enumerate(files, 1):
        days = resample_daily(root / "features" / "1m" / f"{sym}.csv.gz")
        if len(days) < 60:
            continue
        closes = [x[4] for x in days]; opens = [x[1] for x in days]; highs = [x[2] for x in days]
        N = len(days)
        for t in range(40, N - max(HORIZONS) - 1):
            c = closes[t]
            if c <= 0 or closes[t - 30] <= 0 or opens[t + 1] <= 0:
                continue
            mom30 = c / closes[t - 30] - 1.0
            mom7 = c / closes[t - 7] - 1.0
            ma50 = sum(closes[t - 49:t + 1]) / 50.0
            ma50rel = c / ma50 - 1.0 if ma50 > 0 else 0.0
            hh30 = max(highs[t - 29:t + 1])
            ddown = c / hh30 - 1.0 if hh30 > 0 else 0.0
            fwd = {h: opens[t + 1 + h] / opens[t + 1] - 1.0 - COST for h in HORIZONS}
            rec = {"sym": sym, "date": days[t][0], "mom30": mom30, "mom7": mom7,
                   "ma50rel": ma50rel, "ddown": ddown, "fwd": fwd}
            rows.append(rec)
            panel.setdefault(days[t][0], []).append((sym, mom30, fwd[7]))
            dates_all.add(days[t][0])
        print(f"[{n}/{len(files)}] {sym} days={len(days)}", flush=True)

    dates_sorted = sorted(dates_all)
    split = dates_sorted[int(len(dates_sorted) * 0.667)] if dates_sorted else "9999"

    def agg(recs, keyfn, hold):
        d = defaultdict(lambda: [0, 0.0, 0])
        for r in recs:
            k = keyfn(r)
            if k is None: continue
            y = r["fwd"][hold]; c = d[k]; c[0] += 1; c[1] += y
            if y > 0: c[2] += 1
        return d

    def fmt(c):
        n, s, w = c
        return f"net{s/n*100:+.3f}% win{100*w/n:.0f}% n={n}" if n else "n=0"

    def bucket_signed(x):
        if x <= -0.10: return "1_<=-10%"
        if x <= -0.03: return "2_-10..-3%"
        if x < 0.03: return "3_-3..3%"
        if x < 0.10: return "4_3..10%"
        return "5_>=10%"

    L = ["# Pivot P1 -- daily-horizon edge sweep (forward NET, 20bps cost)\n"]
    for half in ("train", "test"):
        sub = [r for r in rows if (r["date"] <= split) == (half == "train")]
        L.append(f"\n===== {half.upper()} ({len(sub)} obs) =====")
        L.append("## (A) TS momentum: past-30d return bucket -> forward 7d NET")
        for k, c in sorted(agg(sub, lambda r: bucket_signed(r["mom30"]), 7).items()):
            L.append(f"  mom30 {k:<12}: {fmt(c)}")
        L.append("## (B) Trend: price vs MA50 -> forward 7d NET")
        for k, c in sorted(agg(sub, lambda r: "above_MA50" if r["ma50rel"] > 0 else "below_MA50", 7).items()):
            L.append(f"  {k:<12}: {fmt(c)}")
        L.append("## (C) Mean-reversion: drawdown-from-30d-high bucket -> forward 7d NET")
        for k, c in sorted(agg(sub, lambda r: bucket_signed(r["ddown"]), 7).items()):
            L.append(f"  ddown {k:<12}: {fmt(c)}")

    # (D) cross-sectional momentum: per date, top vs bottom decile by mom30 -> fwd7
    L.append("\n## (D) CROSS-SECTIONAL momentum (rank by past-30d return), forward 7d NET")
    for half in ("train", "test"):
        ls = [0, 0.0]; lo = [0, 0.0]; topw = [0, 0]
        for dt, lst in panel.items():
            if (dt <= split) != (half == "train"):
                continue
            if len(lst) < 10:
                continue
            ranked = sorted(lst, key=lambda x: x[1])
            d = max(1, len(ranked) // 10)
            bottom = ranked[:d]; top = ranked[-d:]
            xmean = sum(x[2] for x in lst) / len(lst)
            top_m = sum(x[2] for x in top) / len(top)
            bot_m = sum(x[2] for x in bottom) / len(bottom)
            ls[0] += 1; ls[1] += (top_m - bot_m) - 2 * COST
            lo[0] += 1; lo[1] += (top_m - xmean) - COST
            topw[0] += len(top); topw[1] += sum(1 for x in top if x[2] > 0)
        if ls[0]:
            L.append(f"  {half}: long-short {ls[1]/ls[0]*100:+.3f}%/day(n={ls[0]})  long-only(top vs xmean) {lo[1]/lo[0]*100:+.3f}%/day  top-win {100*topw[1]/max(1,topw[0]):.0f}%")

    report = "\n".join(L) + "\n"
    (args.output_dir / "pivot-p1-daily.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "pivot-p1-daily.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
