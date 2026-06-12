#!/usr/bin/env python
"""Pivot P4 feasibility: dollar-neutral long-short on EXISTING data.

The whole research program converges on one root cause: "long-only spot in a bear
market cannot win." P4 (a shorting/derivatives venue) is the proposed structural
unlock, but building it is a large data-collection commitment. Before that, this
script answers the decisive question WITH DATA WE ALREADY HAVE: if we could short,
would a market-NEUTRAL (dollar-neutral long-short) version of our daily cross-
sectional signals have positive, OOS-stable expectancy after cost?

Each rebalance: rank the universe by a signal, go LONG the top quintile and SHORT
the bottom quintile, dollar-neutral (beta removed). Costed at 20bps per side per
rebalance. Signals tested: 7d momentum, 30d momentum, 7d reversal, and the BTC-
relative cross-exchange premium (from the cached Binance daily). Full equity curve,
train/test OOS split, total return / maxDD / Sharpe. This removes the bear-beta
that buried every long-only test; if it is STILL negative/unstable OOS, even P4
will not unlock positive expectancy and the NO-GO is structural, not venue-bound.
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

COST = 0.002          # per side, per rebalance turnover
REBAL = 7
UNIVERSE = ("ETH XRP SOL DOGE ADA AVAX LINK DOT TRX POL NEAR APT ARB SUI SEI INJ TIA "
            "BCH ETC XLM HBAR ALGO VET SAND AAVE STX IMX GRT")


def daily_closes(path):
    out = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out[r["timestamp_utc"][:10]] = float(r["close"])
    return out


def metrics(equity):
    if len(equity) < 2:
        return (0, 0, 0)
    rets = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity)) if equity[i - 1] > 0]
    tot = equity[-1] / equity[0] - 1
    peak = equity[0]; mdd = 0.0
    for v in equity:
        peak = max(peak, v); mdd = max(mdd, (peak - v) / peak if peak > 0 else 0)
    if not rets:
        return (tot * 100, mdd * 100, 0)
    mu = sum(rets) / len(rets); sd = (sum((x - mu) ** 2 for x in rets) / max(1, len(rets) - 1)) ** 0.5
    sharpe = (mu / sd * math.sqrt(365)) if sd > 0 else 0
    return (tot * 100, mdd * 100, sharpe)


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

    # optional premium signal from cached Binance daily (written by pivot_p3a)
    bcache_path = args.output_dir.parent / "p3a-kimchi" / "binance_daily_cache.json"
    bcache = json.loads(bcache_path.read_text(encoding="utf-8")) if bcache_path.exists() else {}

    coins = {}
    for b in UNIVERSE.split():
        p = root / "features" / "1m" / f"{b}-KRW.csv.gz"
        if p.exists():
            coins[b] = daily_closes(p)
        print(f"{b} loaded", flush=True)
    btc = daily_closes(root / "features" / "1m" / "BTC-KRW.csv.gz")
    dates = sorted(set().union(*[set(c.keys()) for c in coins.values()]))
    btc_usd = bcache.get("BTCUSDT", {})

    def close(b, d):
        return coins[b].get(d)

    def signal(b, i, kind):
        d = dates[i]; c = close(b, d)
        if not c or c <= 0:
            return None
        if kind == "mom7":
            p = close(b, dates[i - 7]) if i >= 7 else None
            return (c / p - 1) if (p and p > 0) else None
        if kind == "mom30":
            p = close(b, dates[i - 30]) if i >= 30 else None
            return (c / p - 1) if (p and p > 0) else None
        if kind == "rev7":
            p = close(b, dates[i - 7]) if i >= 7 else None
            return (-(c / p - 1)) if (p and p > 0) else None
        if kind == "premium":  # BTC-relative cross-exchange premium
            bu = bcache.get(b + "USDT", {}).get(d); kb = close("__BTCKRW__", d) if False else btc.get(d)
            bb = btc_usd.get(d)
            if bu and bb and kb and bu > 0 and bb > 0:
                return (c / bu) / (kb / bb) - 1.0
            return None
        return None

    def fwd_ret(b, i, h):  # close-to-close gross
        a = close(b, dates[i + h]) if i + h < len(dates) else None
        e = close(b, dates[i])
        return (a / e - 1) if (a and e and e > 0) else None

    split_idx = int(len(dates) * 0.667)

    L = [f"# Pivot P4 feasibility -- dollar-neutral long-short ({len(coins)} coins, {len(dates)} days)\n"]
    L.append("Long top-quintile / short bottom-quintile by signal, dollar-neutral, weekly rebal, 20bps/side.")
    L.append("Question: with beta removed (shortable venue), is any signal positive AND OOS-stable?\n")
    L.append(f"{'signal':>9} {'half':>6} {'totRet%':>9} {'maxDD%':>8} {'Sharpe':>7} {'rebals':>7}")

    for kind in ("mom7", "mom30", "rev7", "premium"):
        eq = {"train": [1.0], "test": [1.0]}
        nreb = {"train": 0, "test": 0}
        # walk day by day; rebalance every REBAL days, hold the L/S book in between
        book = None  # (longs, shorts)
        for i in range(31, len(dates) - 1):
            half = "train" if i <= split_idx else "test"
            if (i % REBAL) == 0 or book is None:
                ranked = [(b, signal(b, i, kind)) for b in coins]
                ranked = [(b, s) for b, s in ranked if s is not None]
                if len(ranked) >= 10:
                    ranked.sort(key=lambda x: x[1])
                    k = max(1, len(ranked) // 5)
                    book = ([b for b, _ in ranked[-k:]], [b for b, _ in ranked[:k]])
                    nreb[half] += 1
                    turn_cost = 2 * COST  # both legs turn over
                else:
                    turn_cost = 0.0
            else:
                turn_cost = 0.0
            if not book:
                continue
            longs, shorts = book
            lr = [fwd_ret(b, i, 1) for b in longs]; lr = [x for x in lr if x is not None]
            sr = [fwd_ret(b, i, 1) for b in shorts]; sr = [x for x in sr if x is not None]
            if not lr or not sr:
                continue
            day_pnl = (sum(lr) / len(lr)) - (sum(sr) / len(sr))  # long minus short
            eq[half].append(eq[half][-1] * (1 + day_pnl) * (1 - turn_cost))
        for half in ("train", "test"):
            m = metrics(eq[half])
            L.append(f"{kind:>9} {half:>6} {m[0]:>9.1f} {m[1]:>8.1f} {m[2]:>7.2f} {nreb[half]:>7}")

    report = "\n".join(L) + "\n"
    (args.output_dir / "pivot-p4-neutral.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "pivot-p4-neutral.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
