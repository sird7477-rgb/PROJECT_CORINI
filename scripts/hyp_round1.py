#!/usr/bin/env python
"""Hypothesis round 1: probe the fast-drop reversal edge from several angles.

Events = a 15-minute drop on a major (de-clustered, min gap 15m). For each event
we store the drop, its volatility-normalized z-score (drop / realized_vol_15m),
BTC's concurrent 60m move, a capitulation-volume flag, and forward GROSS returns
at many holds (cost/slippage applied at aggregation). Then:
  H1 hold curve, H2 z-score vs raw %, H3 market-wide vs idiosyncratic,
  H4 breakeven extra-slippage, H5 capitulation volume, H6 retracement fraction.
"""
from __future__ import annotations
import argparse, csv, gzip, json, statistics, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

DROP_WIN = 15
HOLDS = (5, 10, 15, 20, 30, 45, 60, 90, 120)
FEE = 0.001  # one-way fee (10bps round trip total base)
MAJORS = "BTC-KRW,ETH-KRW,XRP-KRW,SOL-KRW,DOGE-KRW,ADA-KRW"


def net(gross, extra_slip):
    # round-trip cost = 2*fee + base slippage(10bps) + extra entry slippage
    return gross - (2 * FEE + 0.001 + extra_slip)


def agg_mean(events, key_fn, hold, extra_slip=0.0):
    buckets = {}
    for e in events:
        k = key_fn(e)
        if k is None:
            continue
        g = e["fwd"].get(hold)
        if g is None:
            continue
        d = buckets.setdefault(k, [0, 0.0, 0])
        y = net(g, extra_slip)
        d[0] += 1; d[1] += y
        if y > 0: d[2] += 1
    return buckets


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--threshold", type=float, default=0.025)
    ap.add_argument("--majors", default=MAJORS)
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    if not validate_artifact_manifest(args.manifest_path, validation_as_of=as_of).ready:
        print("artifact_not_ready"); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)

    btc_ret60 = {}
    with gzip.open(root / "market" / "btc-state-1m.csv.gz", "rt", encoding="utf-8") as h:
        for r in csv.DictReader(h):
            ts = r.get("timestamp_utc")
            if ts: btc_ret60[ts] = float(r.get("btc_return_60m") or 0.0)

    events = []
    maxh = max(HOLDS)
    for sym in [m.strip() for m in args.majors.split(",") if m.strip()]:
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        rows = list(csv.DictReader(gzip.open(path, "rt", encoding="utf-8")))
        opens = [float(r["open"]) for r in rows]; closes = [float(r["close"]) for r in rows]
        N = len(rows); last = -10 ** 9
        for i in range(DROP_WIN, N - maxh - 1):
            if closes[i - DROP_WIN] <= 0 or opens[i + 1] <= 0:
                continue
            drop = closes[i] / closes[i - DROP_WIN] - 1.0
            if drop > -args.threshold or i - last < DROP_WIN:
                continue
            last = i
            rv = float(rows[i].get("realized_volatility_15m") or 0.0)
            qv5 = float(rows[i].get("rolling_quote_volume_5m") or 0.0); qv15 = float(rows[i].get("rolling_quote_volume_15m") or 0.0)
            entry = opens[i + 1]
            events.append({
                "sym": sym, "drop": drop, "rv": rv,
                "z": (abs(drop) / rv) if rv > 0 else 0.0,
                "btc60": btc_ret60.get(rows[i]["timestamp_utc"], 0.0),
                "vsurge": (qv15 > 0 and qv5 / (qv15 / 3.0) >= 2.0),
                "fwd": {h: opens[i + 1 + h] / entry - 1.0 for h in HOLDS},
                "entry": entry,
            })
        print(f"{sym} events so far {len(events)}", flush=True)

    L = [f"# Hypothesis round 1 — fast-drop reversal (15m drop>={args.threshold*100:.1f}%, {len(events)} events)\n"]

    L.append("\n## H1 hold curve (net %, win%) — best exit horizon")
    for h in HOLDS:
        b = agg_mean(events, lambda e: "all", h)["all"]
        L.append(f"  hold {h:>3}m: net {b[1]/b[0]*100:+.3f}%  win {100*b[2]/b[0]:.0f}%  (n={b[0]})")

    L.append("\n## H2 z-score buckets (drop/realized_vol_15m), hold 30m")
    def zb(e):
        z = e["z"]
        return "z<3" if z < 3 else "z3-6" if z < 6 else "z6-10" if z < 10 else "z>=10"
    for k, b in sorted(agg_mean(events, zb, 30).items()):
        L.append(f"  {k:<7}: net {b[1]/b[0]*100:+.3f}%  win {100*b[2]/b[0]:.0f}%  (n={b[0]})")

    L.append("\n## H3 market-wide vs idiosyncratic (BTC 60m move at event), hold 30m / 60m")
    def bb(e):
        x = e["btc60"]
        return "btc<=-2%" if x <= -0.02 else "btc-2..-0.5%" if x <= -0.005 else "btc flat/up"
    for h in (30, 60):
        L.append(f"  -- hold {h}m --")
        for k, b in sorted(agg_mean(events, bb, h).items()):
            L.append(f"    {k:<13}: net {b[1]/b[0]*100:+.3f}%  win {100*b[2]/b[0]:.0f}%  (n={b[0]})")

    L.append("\n## H4 breakeven extra entry-slippage (hold 30m) — where the edge dies")
    for es in (0.0, 0.001, 0.002, 0.003, 0.005):
        b = agg_mean(events, lambda e: "all", 30, extra_slip=es)["all"]
        L.append(f"  +{es*10000:>4.0f}bps slip: net {b[1]/b[0]*100:+.3f}%  win {100*b[2]/b[0]:.0f}%")

    L.append("\n## H5 capitulation volume (quote-vol surge at the drop), hold 30m")
    for k, b in sorted(agg_mean(events, lambda e: "vol_surge" if e["vsurge"] else "vol_normal", 30).items()):
        L.append(f"  {k:<11}: net {b[1]/b[0]*100:+.3f}%  win {100*b[2]/b[0]:.0f}%  (n={b[0]})")

    L.append("\n## H6 retracement: how much of the drop recovers by hold (median fwd / |drop|)")
    for h in (15, 30, 60, 120):
        fr = [e["fwd"][h] / abs(e["drop"]) for e in events if abs(e["drop"]) > 0]
        L.append(f"  hold {h:>3}m: median recovery = {statistics.median(fr)*100:.1f}% of the drop  (mean {statistics.mean(fr)*100:.1f}%)")

    report = "\n".join(L) + "\n"
    (args.output_dir / "hyp-round1.md").write_text(report, encoding="utf-8")
    print("=" * 60); print(report); print("WROTE", args.output_dir / "hyp-round1.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
