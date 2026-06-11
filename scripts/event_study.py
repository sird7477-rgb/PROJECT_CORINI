#!/usr/bin/env python
"""Event study on major coins: characterise indicator state and forward behaviour
at moments of a >= threshold up/down move.

For each major symbol, every bar where |return_5m| or |return_60m| crosses a
threshold is an event. At each event we record the indicator state (volume surge,
realized vol, session, market regime, BTC's concurrent 60m move = market-wide vs
idiosyncratic) and the LOOKAHEAD-SAFE forward NET return (next-open entry, h-min
exit, 20bps cost) at 5/15/30/60m. Aggregation shows, per shock type/direction/
magnitude and per conditioner, whether a post-event LONG continues or reverts and
whether it beats cost.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest
from corini.realistic_intraday_lab import _artifact_state_and_regime

HORIZONS = (5, 15, 30, 60)
COST = 0.002
MAJORS_DEFAULT = "BTC-KRW,ETH-KRW,XRP-KRW,SOL-KRW,DOGE-KRW,ADA-KRW"


def mag_bucket_5m(r):
    a = abs(r)
    if a >= 0.03: return ">=3%"
    if a >= 0.02: return "2-3%"
    return "1-2%"


def mag_bucket_60m(r):
    a = abs(r)
    if a >= 0.05: return ">=5%"
    return "2-5%"


def add(agg, key, fwd):
    d = agg.setdefault(key, {h: [0, 0.0, 0] for h in HORIZONS})
    for h in HORIZONS:
        y = fwd[h]
        if y is None:
            continue
        d[h][0] += 1; d[h][1] += y
        if y > 0: d[h][2] += 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--majors", default=MAJORS_DEFAULT)
    args = ap.parse_args()

    manifest = json.loads(args.manifest_path.read_text(encoding="utf-8"))
    root = args.manifest_path.parent
    as_of = parse_utc_datetime(str(manifest.get("validated_at") or manifest.get("created_at")), field_name="validated_at")
    val = validate_artifact_manifest(args.manifest_path, validation_as_of=as_of)
    if not val.ready:
        print("artifact_not_ready:", ";".join(val.failure_reasons)); return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)

    _, regime = _artifact_state_and_regime(root)
    btc_ret60 = {}
    bp = root / "market" / "btc-state-1m.csv.gz"
    with gzip.open(bp, "rt", encoding="utf-8") as h:
        for r in csv.DictReader(h):
            ts = r.get("timestamp_utc")
            if ts:
                btc_ret60[ts] = float(r.get("btc_return_60m") or 0.0)

    majors = [m.strip() for m in args.majors.split(",") if m.strip()]
    agg = {}
    event_count = 0
    for sym in majors:
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            print(f"skip {sym} (missing)", flush=True); continue
        rows = []
        with gzip.open(path, "rt", encoding="utf-8") as h:
            rows = list(csv.DictReader(h))
        opens = [float(r["open"]) for r in rows]
        N = len(rows); maxh = max(HORIZONS)
        for i in range(N - maxh - 1):
            row = rows[i]
            try:
                r5 = float(row.get("return_5m") or 0.0); r60 = float(row.get("return_60m") or 0.0)
            except ValueError:
                continue
            triggers = []
            if abs(r5) >= 0.01: triggers.append(("5m", "up" if r5 > 0 else "down", mag_bucket_5m(r5)))
            if abs(r60) >= 0.02: triggers.append(("60m", "up" if r60 > 0 else "down", mag_bucket_60m(r60)))
            if not triggers:
                continue
            entry = opens[i + 1]
            if entry <= 0:
                continue
            fwd = {h: (opens[i + 1 + h] / entry - 1.0 - COST) for h in HORIZONS}
            ts = row["timestamp_utc"]
            # conditioners
            qv5 = float(row.get("rolling_quote_volume_5m") or 0.0); qv15 = float(row.get("rolling_quote_volume_15m") or 0.0)
            vsurge = "vol_surge" if (qv15 > 0 and qv5 / (qv15 / 3.0) >= 1.5) else "vol_normal"
            br = btc_ret60.get(ts, 0.0)
            reg = regime.get(ts, "unknown")
            sess = row.get("session_window") or "unknown"
            for win, direction, mag in triggers:
                # market-wide vs idiosyncratic: does BTC's 60m move agree in sign with the shock?
                if direction == "down":
                    btc_align = "btc_down_too" if br <= -0.005 else "coin_only"
                else:
                    btc_align = "btc_up_too" if br >= 0.005 else "coin_only"
                event_count += 1
                add(agg, ("ALL", win, direction, mag), fwd)
                add(agg, (sym, win, direction, mag), fwd)
                add(agg, ("ALL", win, direction, "COND_btc:" + btc_align), fwd)
                add(agg, ("ALL", win, direction, "COND_vol:" + vsurge), fwd)
                add(agg, ("ALL", win, direction, "COND_regime:" + reg), fwd)
                add(agg, ("ALL", win, direction, "COND_session:" + sess), fwd)
        print(f"{sym} processed (events so far {event_count})", flush=True)

    def fmt(key):
        d = agg[key]
        parts = []
        for h in HORIZONS:
            n, s, w = d[h]
            if n == 0:
                parts.append(f"h{h}: n=0"); continue
            parts.append(f"h{h}: {s/n*100:+.3f}% win{100*w/n:.0f}% (n={n})")
        return " | ".join(parts)

    lines = ["# Event study on major coins (forward NET return after >=threshold moves, 20bps cost)\n",
             "Positive forward % = a LONG taken after the event is profitable net of cost.\n"]
    for scope in ("ALL",):
        for win in ("5m", "60m"):
            for direction in ("down", "up"):
                lines.append(f"\n## {win} {direction}-shock (LONG after the move)")
                for key in sorted(k for k in agg if k[0] == scope and k[1] == win and k[2] == direction and not k[3].startswith("COND")):
                    lines.append(f"  mag {key[3]:<6} {fmt(key)}")
                lines.append("  -- conditioners (forward, all magnitudes) --")
                for key in sorted(k for k in agg if k[0] == scope and k[1] == win and k[2] == direction and k[3].startswith("COND")):
                    lines.append(f"  {key[3]:<24} {fmt(key)}")
    lines.append("\n## Per-major (60m down-shock, the B-signal analogue)")
    for sym in majors:
        for key in sorted(k for k in agg if k[0] == sym and k[1] == "60m" and k[2] == "down" and not k[3].startswith("COND")):
            lines.append(f"  {sym:<10} mag {key[3]:<6} {fmt(key)}")
    report = "\n".join(lines) + "\n"
    (args.output_dir / "event-study.md").write_text(report, encoding="utf-8")
    print("=" * 60); print(report); print("WROTE", args.output_dir / "event-study.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
