#!/usr/bin/env python
"""Direct test of the user's challenge: can ANY long/cash strategy END our 1-year
Upbit bear (2025-06..2026-06) with a POSITIVE return?

No per-trade-alpha framing -- just build the actual EQUITY CURVE of a panel of honest
long-only / long-cash strategies on our real daily data and report each one's final
return and max drawdown. If even the best ends negative, that is the empirical answer
to "you can't profit in a sustained bear long-only (you need to short)." If something
ends positive, the user is right and we found it. Strategies catch individual-coin
uptrends (per-coin trend, momentum rotation) so new-listing pumps inside the bear get
a fair chance. Daily bars (robust to 1m gap-fill). 20bps rebalance cost. ASCII.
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


def daily_closes(path):
    out = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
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

    files = sorted(Path(p).name[:-7] for p in manifest["required_files"]
                   if p.startswith("features/1m/") and p.endswith(".csv.gz"))
    coins = {}
    for n, sym in enumerate(files, 1):
        c = daily_closes(root / "features" / "1m" / f"{sym}.csv.gz")
        if len(c) >= 200:
            coins[sym] = c
        if n % 50 == 0:
            print(f"loaded {n}/{len(files)}", flush=True)
    btc = coins.get("BTC-KRW", {})
    dates = sorted(set().union(*[set(c) for c in coins.values()]))
    print(f"coins={len(coins)} dates={len(dates)} ({dates[0]}..{dates[-1]})", flush=True)

    def ret(sym, i):
        c = coins[sym]
        a = c.get(dates[i]); b = c.get(dates[i - 1])
        return (a / b - 1) if (a and b and b > 0) else None
    btc_close = [btc.get(d) for d in dates]
    def btc_up(i):
        if i < 31: return False
        a = btc_close[i - 1]; b = btc_close[i - 31]
        return (a and b and b > 0 and a / b - 1 > 0)
    def above_ma(c, i, w=30):
        if i < w: return False
        vals = [c.get(dates[j]) for j in range(i - w, i)]
        vals = [v for v in vals if v]
        cur = c.get(dates[i - 1])
        return bool(vals and cur and cur > sum(vals) / len(vals))
    def mom(c, i, w=30):
        a = c.get(dates[i - 1]) if i >= 1 else None
        b = c.get(dates[i - 1 - w]) if i - 1 - w >= 0 else None
        return (a / b - 1) if (a and b and b > 0) else None

    strat = ("BTC_BH", "EW_BH", "EW_defensive", "perCoin_trend", "mom_rotation", "dip_buy")
    eq = {s: [1.0] for s in strat}
    for i in range(1, len(dates)):
        avail = [s for s in coins if ret(s, i) is not None]
        rebal = (i % REBAL == 0)
        rb = (ret("BTC-KRW", i) if "BTC-KRW" in coins else None) or 0.0
        eq["BTC_BH"].append(eq["BTC_BH"][-1] * (1 + rb))
        rew = sum(ret(s, i) for s in avail) / len(avail) if avail else 0.0
        eq["EW_BH"].append(eq["EW_BH"][-1] * (1 + rew))
        inmkt = btc_up(i)
        eq["EW_defensive"].append(eq["EW_defensive"][-1] * (1 + (rew if inmkt else 0.0)) * (1 - (COST if rebal and inmkt else 0)))
        # per-coin trend: hold only coins above their own 30d MA, EW across them
        held = [s for s in avail if above_ma(coins[s], i)]
        rpt = sum(ret(s, i) for s in held) / len(held) if held else 0.0
        eq["perCoin_trend"].append(eq["perCoin_trend"][-1] * (1 + rpt) * (1 - (COST if rebal else 0)))
        # momentum rotation: top-10 by 30d momentum, EW
        rk = [(s, mom(coins[s], i)) for s in avail if mom(coins[s], i) is not None]
        rk.sort(key=lambda x: -x[1]); top = [s for s, _ in rk[:10]]
        rmr = sum(ret(s, i) for s in top) / len(top) if top else 0.0
        eq["mom_rotation"].append(eq["mom_rotation"][-1] * (1 + rmr) * (1 - (COST if rebal else 0)))
        # dip-buy: hold coins that fell >5% on prior day (mean-revert), EW, 1-day hold
        dip = [s for s in avail if (ret(s, i - 1) is not None and ret(s, i - 1) <= -0.05)] if i >= 2 else []
        rdp = sum(ret(s, i) for s in dip) / len(dip) - COST if dip else 0.0
        eq["dip_buy"].append(eq["dip_buy"][-1] * (1 + rdp))

    # best single coin (hindsight ceiling) -- use each coin's own first/last available close
    best = None
    for s, c in coins.items():
        ds = sorted(c)
        if len(ds) < 2:
            continue
        e = c[ds[0]]; f = c[ds[-1]]
        if e and e > 0:
            r = f / e - 1
            if best is None or r > best[1]:
                best = (s, r)
    if best is None:
        best = ("n/a", 0.0)

    L = [f"# Can any long/cash strategy profit in our 1-year bear? ({dates[0]}..{dates[-1]}, {len(coins)} coins)\n"]
    L.append(f"{'strategy':>16} {'finalRet%':>10} {'maxDD%':>8}  ends>0?")
    any_pos = False
    for s in strat:
        fr = (eq[s][-1] - 1) * 100; dd = mdd(eq[s])
        pos = "YES" if fr > 0 else "no"
        if fr > 0: any_pos = True
        L.append(f"{s:>16} {fr:>10.1f} {dd:>8.1f}  {pos}")
    L.append(f"\n  best single coin (hindsight ceiling): {best[0]} {best[1]*100:+.0f}%")
    L.append(f"\n  ANY long/cash strategy ends positive? {'YES' if any_pos else 'NO'}")
    L.append("  If NO: profiting in a sustained long-only-spot bear requires shorting (futures),")
    L.append("  not better long timing -- the structural ceiling here is capital preservation.")
    report = "\n".join(L) + "\n"
    (args.output_dir / "profit-in-bear.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "profit-in-bear.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
