#!/usr/bin/env python
"""Cost break-even analysis -- does any measured signal survive a LOWER cost?

Every backtest assumed a 20bps taker round trip. The edge study stored, per
feature bucket / horizon, the sum and sum-of-squares of NET forward returns (gross
minus 0.002). Since net = gross - cost, we can recover gross = net + 0.002 and
re-evaluate at ANY cost without reprocessing: the break-even round-trip cost of a
bucket is exactly its gross mean (the cost at which net hits zero). Variance is
shift-invariant, so the t-stat for gross uses the same SE.

This finds, across all buckets/horizons, the signals with the largest gross edge
that is ALSO positive in BOTH train and test (OOS-persistent), reports each one's
break-even cost, and sweeps net expectancy at 0 / 5 / 10 / 15 / 20 bps. If the best
break-even cost is below a realistic maker cost (~5-10bps), then cheaper execution
cannot rescue the signal and the wall is signal absence, not cost. ASCII output.
"""
from __future__ import annotations
import argparse, json, math, sys
from pathlib import Path

BASELINE_COST = 0.002    # the cost baked into the stored NET sums
GRID = (0.0, 0.0005, 0.001, 0.0015, 0.002)   # 0/5/10/15/20 bps round trip


def stat(cell):
    n, s, s2 = cell
    if n < 2:
        return n, 0.0, 0.0
    net_mean = s / n
    var = max(s2 / n - net_mean * net_mean, 0.0)
    se = math.sqrt(var / n) if n else 0.0
    gross = net_mean + BASELINE_COST
    t_gross = gross / se if se > 0 else 0.0
    return n, gross, t_gross


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--edge-json", required=True, type=Path, action="append",
                    help="path(s) to edge-study.json (repeat for own + relational)")
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()

    rows = []   # (feat, bucket, h, n_tr, gross_tr, t_tr, n_te, gross_te, t_te, src)
    for ej in args.edge_json:
        agg = json.loads(ej.read_text(encoding="utf-8"))
        src = ej.parent.name
        for feat in agg:
            bsets = set()
            for sp in ("train", "test"):
                bsets |= set(agg[feat].get(sp, {}).keys())
            for bucket in bsets:
                for h in ("5", "15", "30", "60"):
                    tr = agg[feat].get("train", {}).get(bucket, {}).get(h, [0, 0, 0])
                    te = agg[feat].get("test", {}).get(bucket, {}).get(h, [0, 0, 0])
                    ntr, gtr, ttr = stat(tr)
                    nte, gte, tte = stat(te)
                    if ntr < 50 or nte < 50:
                        continue
                    rows.append((feat, bucket, h, ntr, gtr, ttr, nte, gte, tte, src))

    L = ["# Cost break-even analysis (gross recovered from stored net; cost-grid sweep)\n"]
    L.append("Break-even cost = gross mean (round-trip cost at which net = 0).")
    L.append("A signal is rescuable by cheaper (maker) execution ONLY if its OOS break-even")
    L.append("cost exceeds a realistic maker round-trip (~5-10 bps) AND it is OOS-persistent.\n")

    # OOS-persistent positive: gross>0 in BOTH train and test
    persistent = [r for r in rows if r[4] > 0 and r[7] > 0]
    persistent.sort(key=lambda r: -r[7])   # by test gross (= test break-even cost)

    L.append("## Top OOS-persistent positive-gross signals (train>0 AND test>0), by test break-even")
    L.append(f"{'feat[bucket] h':<46}{'tr_gross':>9}{'te_gross':>9}{'te_t':>6}{'BE_cost':>9}{'n_te':>8}")
    if not persistent:
        L.append("  NONE -- no bucket has positive gross in both train and test.")
    for feat, bucket, h, ntr, gtr, ttr, nte, gte, tte, src in persistent[:25]:
        tag = f"{feat}[{bucket}] h{h}"
        L.append(f"{tag:<46}{gtr*100:>8.3f}%{gte*100:>8.3f}%{tte:>6.0f}{gte*1e4:>7.1f}bp{nte:>8}")

    # cost sweep for the single best OOS-persistent signal
    L.append("\n## Net expectancy vs round-trip cost -- best OOS-persistent signal")
    if persistent:
        best = persistent[0]
        L.append(f"  signal: {best[0]}[{best[1]}] h{best[2]}  (test gross {best[7]*100:+.3f}%/trade)")
        L.append(f"  {'cost':>8} {'train_net':>11} {'test_net':>11}")
        for c in GRID:
            L.append(f"  {c*1e4:>5.0f}bp {(best[4]-c)*100:>10.3f}% {(best[7]-c)*100:>10.3f}%")
    else:
        L.append("  n/a")

    # the honest counterpoint: how many persistent signals clear a 10bps maker wall OOS?
    clear10 = [r for r in persistent if r[7] > 0.001]
    clear5 = [r for r in persistent if r[7] > 0.0005]
    L.append("\n## Verdict")
    L.append(f"  OOS-persistent positive-gross buckets: {len(persistent)}")
    L.append(f"  ... with test break-even > 5 bps (would survive a 5bps maker rt):  {len(clear5)}")
    L.append(f"  ... with test break-even > 10 bps (would survive a 10bps maker rt): {len(clear10)}")
    L.append("  NOTE: this flat-cost recovery is OPTIMISTIC for maker execution -- maker fills")
    L.append("  suffer adverse selection (you fill on the losing side), and crash-bounce signals")
    L.append("  face state-dependent slippage (0.12-0.40x the drop) that a low fee does not touch.")
    L.append("  So a positive break-even here is necessary but NOT sufficient; a non-positive one")
    L.append("  is decisive (no cost can rescue a signal with no gross edge).")

    report = "\n".join(L) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report, encoding="utf-8")
    print("WROTE", args.output)
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
