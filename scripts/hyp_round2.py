#!/usr/bin/env python
"""Hypothesis round 2 — validate the market-wide fast-drop reversal toward GO/NO-GO.

Events = a 15m drop on a liquid coin (de-clustered). The round-1 winner is the
market-wide filter (coin drop AND BTC also down). Here we (R2a) scan the BTC x
coin threshold grid, (R2b) widen the universe for frequency, (R2c) test temporal
stability across chronological quartiles, and (R2d) apply DROP-SCALED slippage
(crash realism) to see whether the filtered edge survives. ASCII-only output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, statistics, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

DROP_WIN = 15
HOLD = 30
FWD = (30, 45, 60)
FEE = 0.001
UNIVERSE = ("BTC-KRW ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW AVAX-KRW LINK-KRW DOT-KRW TRX-KRW "
            "POL-KRW ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW LTC-KRW "
            "BCH-KRW ETC-KRW XLM-KRW HBAR-KRW ALGO-KRW VET-KRW SAND-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW SHIB-KRW")


def base_net(gross):
    return gross - (2 * FEE + 0.001)  # base round trip = 20bps


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--universe", default=UNIVERSE)
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    if not validate_artifact_manifest(args.manifest_path, validation_as_of=as_of).ready:
        print("artifact_not_ready"); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)

    btc60 = {}
    with gzip.open(root / "market" / "btc-state-1m.csv.gz", "rt", encoding="utf-8") as h:
        for r in csv.DictReader(h):
            ts = r.get("timestamp_utc")
            if ts: btc60[ts] = float(r.get("btc_return_60m") or 0.0)

    events = []
    used = 0
    maxh = max(FWD)
    for sym in args.universe.split():
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        used += 1
        # Stream only the columns we need (open/close/timestamp) to avoid holding
        # ~525k row dicts (~1GB) per coin on the RAM-constrained host.
        opens = []; closes = []; tslist = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                opens.append(float(r["open"])); closes.append(float(r["close"])); tslist.append(r["timestamp_utc"])
        N = len(opens); last = -10 ** 9
        for i in range(DROP_WIN, N - maxh - 1):
            if closes[i - DROP_WIN] <= 0 or opens[i + 1] <= 0:
                continue
            drop = closes[i] / closes[i - DROP_WIN] - 1.0
            if drop > -0.02 or i - last < DROP_WIN:
                continue
            last = i
            ts = tslist[i]
            events.append({"sym": sym, "ts": ts, "mag": -drop, "btc": btc60.get(ts, 0.0),
                           "fwd": {h: opens[i + 1 + h] / opens[i + 1] - 1.0 for h in FWD}})
        print(f"{sym} ok (events {len(events)})", flush=True)

    def stats(evs, hold, slip_fn=None):
        n = 0; s = 0.0; w = 0
        for e in evs:
            g = e["fwd"][hold]
            extra = slip_fn(e) if slip_fn else 0.0
            y = base_net(g) - extra
            n += 1; s += y
            if y > 0: w += 1
        return n, (s / n * 100 if n else 0.0), (100 * w / n if n else 0.0)

    L = [f"# Hypothesis round 2 ({used} coins, {len(events)} raw 15m-drop>=2% events)\n"]

    L.append("\n## R2a BTC x coin drop threshold grid (hold 30m): net% / win% / n")
    L.append(f"{'coin>=':>7} | " + " | ".join(f"BTC<=-{int(b*100)}%" for b in (0.0, 0.01, 0.015, 0.02, 0.03)))
    for cd in (0.02, 0.025, 0.03):
        cells = []
        for bd in (0.0, 0.01, 0.015, 0.02, 0.03):
            evs = [e for e in events if e["mag"] >= cd and e["btc"] <= -bd]
            n, net, win = stats(evs, 30)
            cells.append(f"{net:+.2f}/{win:.0f}/{n}")
        L.append(f"{cd*100:>6.1f}% | " + " | ".join(f"{c:>14}" for c in cells))

    # primary filtered set: coin>=2.5% AND BTC<=-2%
    F = [e for e in events if e["mag"] >= 0.025 and e["btc"] <= -0.02]
    L.append(f"\n## Primary filtered edge: coin 15m drop>=2.5% AND BTC60<=-2%  (n={len(F)})")
    for h in FWD:
        n, net, win = stats(F, h)
        L.append(f"  hold {h}m: net {net:+.3f}%  win {win:.0f}%")

    L.append("\n## R2c temporal stability — chronological quartiles (hold 30m)")
    Fs = sorted(F, key=lambda e: e["ts"]); q = max(1, len(Fs) // 4)
    for idx in range(4):
        part = Fs[idx * q: (idx + 1) * q if idx < 3 else len(Fs)]
        n, net, win = stats(part, 30)
        rng = f"{part[0]['ts'][:10]}..{part[-1]['ts'][:10]}" if part else "-"
        L.append(f"  Q{idx+1} ({rng}): net {net:+.3f}%  win {win:.0f}%  n={n}")

    L.append("\n## R2d drop-scaled crash slippage (filtered set, hold 30m)")
    for desc, fn in [("+0", None), ("+0.05*drop", lambda e: 0.05 * e["mag"]),
                     ("+0.10*drop", lambda e: 0.10 * e["mag"]), ("+0.20*drop", lambda e: 0.20 * e["mag"]),
                     ("+flat30bps", lambda e: 0.003), ("+flat50bps", lambda e: 0.005)]:
        n, net, win = stats(F, 30, fn)
        L.append(f"  slip {desc:>11}: net {net:+.3f}%  win {win:.0f}%")

    L.append("\n## R2b frequency: filtered events per coin")
    from collections import Counter
    c = Counter(e["sym"] for e in F)
    L.append("  " + ", ".join(f"{k}:{v}" for k, v in c.most_common()))
    L.append(f"  total filtered events/year = {len(F)} across {used} coins")

    report = "\n".join(L) + "\n"
    (args.output_dir / "hyp-round2.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "hyp-round2.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
