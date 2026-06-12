#!/usr/bin/env python
"""Pivot P3a: kimchi-premium signal (real data collection + backtest).

Collects Binance daily USDT closes for the universe, aligns to our Upbit KRW daily
closes, and computes each coin's premium RELATIVE to BTC's implied KRW/USDT rate:
  premium_i = (KRW_i / USDT_i) / (KRW_BTC / USDT_BTC) - 1
(no external FX needed; BTC bridges the venues). Then tests whether the premium
predicts forward returns: cross-sectional reversion (low-premium coins outperform
high-premium) and premium level/change as a timing signal. OOS train/test, cost.
Binance data is cached to the output dir. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, sys, time, urllib.request
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

COST = 0.002
HORIZONS = (1, 3, 7)
UNIVERSE = ("BTC ETH XRP SOL DOGE ADA AVAX LINK DOT TRX POL ATOM NEAR APT ARB SUI SEI INJ TIA LTC "
            "BCH ETC XLM HBAR ALGO VET SAND AAVE STX IMX GRT")


def binance_daily(sym_usdt, cache):
    if sym_usdt in cache:
        return cache[sym_usdt]
    url = f"https://api.binance.com/api/v3/klines?symbol={sym_usdt}&interval=1d&limit=1000"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = json.loads(urllib.request.urlopen(req, timeout=20).read())
        out = {}
        for k in data:
            import datetime
            d = datetime.datetime.utcfromtimestamp(k[0] / 1000).strftime("%Y-%m-%d")
            out[d] = float(k[4])  # close
        cache[sym_usdt] = out
        return out
    except Exception as e:
        cache[sym_usdt] = {}
        print(f"  binance {sym_usdt} ERR {e}", flush=True)
        return {}


def upbit_daily(path):
    out = {}; d = None
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            day = r["timestamp_utc"][:10]
            out[day] = float(r["close"])
    return out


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
    cache_path = args.output_dir / "binance_daily_cache.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}

    bases = UNIVERSE.split()
    # collect Binance daily + Upbit daily
    binance = {}; upbit = {}
    for b in bases:
        bd = binance_daily(b + "USDT", cache)
        up = root / "features" / "1m" / f"{b}-KRW.csv.gz"
        if bd and up.exists():
            binance[b] = bd; upbit[b] = upbit_daily(up)
        time.sleep(0.1)
        print(f"{b}: binance={len(bd)} upbit={'y' if up.exists() else 'n'}", flush=True)
    cache_path.write_text(json.dumps(cache), encoding="utf-8")

    if "BTC" not in binance:
        print("no BTC binance data"); return 1
    # USDT-KRW lets us compute the TRUE absolute (stablecoin) kimchi premium, no FX feed:
    #   market_prem = (BTC_KRW / USDT_KRW) / BTC_USDT - 1
    usdtkrw_path = root / "features" / "1m" / "USDT-KRW.csv.gz"
    usdtkrw = upbit_daily(usdtkrw_path) if usdtkrw_path.exists() else {}
    # build premium panel: date -> {coin: premium_rel_btc}, and per-coin daily upbit return
    dates = sorted(set(upbit["BTC"]) & set(binance["BTC"]))
    prem = {}   # coin -> {date: premium}
    for b in binance:
        if b == "BTC":
            continue
        pm = {}
        for d in dates:
            ku = upbit.get(b, {}).get(d); bu = binance[b].get(d)
            kb = upbit["BTC"].get(d); bb = binance["BTC"].get(d)
            if ku and bu and kb and bb and bu > 0 and bb > 0:
                implied = kb / bb
                pm[d] = (ku / bu) / implied - 1.0
        prem[b] = pm

    # forward upbit returns (close-to-close, enter next day) per coin
    def fwd(b, d_idx, h):
        ud = upbit[b]
        a = ud.get(dates[d_idx + h]) if d_idx + h < len(dates) else None
        e = ud.get(dates[d_idx]) if d_idx < len(dates) else None
        return (a / e - 1 - COST) if (a and e and e > 0) else None

    split = dates[int(len(dates) * 0.667)]

    # cross-sectional: each date rank coins by premium; do LOW-premium outperform HIGH?
    L = [f"# Pivot P3a kimchi premium (BTC-relative)  ({len(prem)} alts, {len(dates)} days)\n"]
    L.append("Premium_i = (KRW_i/USDT_i)/(KRW_BTC/USDT_BTC) - 1.  Hypothesis: high premium -> mean-revert down (underperform).")
    for half in ("train", "test"):
        L.append(f"\n===== {half.upper()} =====")
        # cross-sectional decile spread (low-premium minus high-premium) forward 7d
        ls = [0, 0.0]; lo = [0, 0.0]
        for di, d in enumerate(dates):
            if (d <= split) != (half == "train"):
                continue
            row = [(b, prem[b][d]) for b in prem if d in prem[b]]
            if len(row) < 10:
                continue
            ranked = sorted(row, key=lambda x: x[1])
            k = max(1, len(ranked) // 5)   # quintiles
            low = ranked[:k]; high = ranked[-k:]
            lf = [fwd(b, di, 7) for b, _ in low]; lf = [x for x in lf if x is not None]
            hf = [fwd(b, di, 7) for b, _ in high]; hf = [x for x in hf if x is not None]
            xf = [fwd(b, di, 7) for b, _ in row]; xf = [x for x in xf if x is not None]
            if lf and hf and xf:
                ls[0] += 1; ls[1] += (sum(lf)/len(lf) - sum(hf)/len(hf)) - 2*COST
                lo[0] += 1; lo[1] += (sum(lf)/len(lf) - sum(xf)/len(xf)) - COST
        if ls[0]:
            L.append(f"  cross-sectional fwd7: long-LOW minus high {ls[1]/ls[0]*100:+.3f}%/day (n={ls[0]})  low-vs-xmean {lo[1]/lo[0]*100:+.3f}%/day")
        # premium-level buckets -> forward 7d net (absolute)
        buck = defaultdict(lambda: [0, 0.0, 0])
        for di, d in enumerate(dates):
            if (d <= split) != (half == "train"):
                continue
            for b in prem:
                if d not in prem[b]:
                    continue
                p = prem[b][d]
                key = "1_p<=-3%" if p <= -0.03 else "2_-3..0%" if p < 0 else "3_0..3%" if p < 0.03 else "4_>=3%"
                y = fwd(b, di, 7)
                if y is None:
                    continue
                c = buck[key]; c[0] += 1; c[1] += y
                if y > 0: c[2] += 1
        L.append("  premium-level -> forward 7d NET (absolute):")
        for k in sorted(buck):
            c = buck[k]
            L.append(f"    {k:<10}: net{c[1]/c[0]*100:+.3f}% win{100*c[2]/c[0]:.0f}% n={c[0]}")

    # ---- ABSOLUTE market-wide kimchi premium (USDT-KRW bridge) ----
    if usdtkrw:
        mkt = {}     # date -> market premium
        for d in dates:
            kb = upbit["BTC"].get(d); bb = binance["BTC"].get(d); uk = usdtkrw.get(d)
            if kb and bb and uk and bb > 0 and uk > 0:
                mkt[d] = (kb / uk) / bb - 1.0
        mdates = [d for d in dates if d in mkt]
        # EW alt forward return (market proxy), enter next day close-to-close
        alts = [b for b in upbit if b != "BTC"]
        def ew_fwd(d_idx, h):
            vals = []
            for b in alts:
                a = upbit[b].get(dates[d_idx + h]) if d_idx + h < len(dates) else None
                e = upbit[b].get(dates[d_idx]) if d_idx < len(dates) else None
                if a and e and e > 0:
                    vals.append(a / e - 1)
            return (sum(vals) / len(vals) - COST) if vals else None
        pvals = sorted(mkt[d] for d in mdates)
        q33 = pvals[len(pvals) // 3]; q67 = pvals[2 * len(pvals) // 3]
        L.append("\n===== MARKET-WIDE ABSOLUTE KIMCHI PREMIUM (USDT-KRW bridge) =====")
        L.append(f"premium = (BTC_KRW/USDT_KRW)/BTC_USDT - 1.  range [{pvals[0]*100:+.2f}%, {pvals[-1]*100:+.2f}%] median {pvals[len(pvals)//2]*100:+.2f}%")
        L.append(f"terciles: low<= {q33*100:+.2f}% < mid <= {q67*100:+.2f}% < high")
        di_of = {d: i for i, d in enumerate(dates)}
        for half in ("train", "test"):
            buck = defaultdict(lambda: [0, 0.0, 0])
            for d in mdates:
                if (d <= split) != (half == "train"):
                    continue
                p = mkt[d]; tag = "1_low" if p <= q33 else "3_high" if p > q67 else "2_mid"
                y = ew_fwd(di_of[d], 7)
                if y is None:
                    continue
                c = buck[tag]; c[0] += 1; c[1] += y
                if y > 0: c[2] += 1
            L.append(f"  --- {half}: premium tercile -> EW-alt forward 7d NET ---")
            for k in sorted(buck):
                c = buck[k]
                if c[0]:
                    L.append(f"    {k:<7}: net{c[1]/c[0]*100:+.3f}% win{100*c[2]/c[0]:.0f}% n={c[0]}")
        # defensive timing: hold EW only when premium NOT in top tercile (overheated->cash)
        for half in ("train", "test"):
            eq_hold = 1.0; eq_def = 1.0; n = 0
            for d in mdates:
                if (d <= split) != (half == "train"):
                    continue
                r = ew_fwd(di_of[d], 1)
                if r is None:
                    continue
                n += 1
                eq_hold *= (1 + r)
                eq_def *= (1 + r) if mkt[d] <= q67 else 1.0   # cash when overheated
            if n:
                L.append(f"  {half}: always-hold EW {(eq_hold-1)*100:+.1f}%  vs  premium-defensive(cash when high) {(eq_def-1)*100:+.1f}%  (n={n}d)")

    report = "\n".join(L) + "\n"
    (args.output_dir / "pivot-p3a-kimchi.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "pivot-p3a-kimchi.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
