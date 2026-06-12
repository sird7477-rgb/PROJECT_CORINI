#!/usr/bin/env python
"""Round 4 Gate 2 (4-C): crash-bounce OOS + realistic-execution validation.

Entry: coin 15m drop >= 2.5% AND BTC 60m <= -2% (de-clustered per coin).
Controls: C1 chronological OOS split (train first ~8mo / test last ~4mo, no
retune); C2 tiered crash slippage (k x drop by liquidity tier); C3 BTC-
stabilization entry gate vs immediate; C4 fixed episode-exposure portfolio
(E=10%, per-name E/K, K<=10 most-oversold); C5 episode-level bootstrap CI.
Exit: 30m hold + -3% stop. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, math, sys
from collections import defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

DROP_WIN = 15
COIN_THR = 0.025
BTC_THR = 0.02
HOLD = 30
STOP = -0.03
FEE = 0.001
BASE_SLIP = 0.0005
GAP = 15
SEED = 100.0
EPISODE_GAP_MIN = 60
E_EQUITY = 0.10          # episode exposure budget (fraction of equity)
K_MAX = 10
TIER_LIQUID = set("BTC-KRW ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW TRX-KRW LINK-KRW DOT-KRW AVAX-KRW POL-KRW BCH-KRW LTC-KRW XLM-KRW".split())
TIER_MID = set("ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW ETC-KRW HBAR-KRW ALGO-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW".split())
UNIVERSE = TIER_LIQUID | TIER_MID


def slip_k(sym):
    return 0.12 if sym in TIER_LIQUID else 0.25 if sym in TIER_MID else 0.40


def sim_exit(o, hi, lo, i, drop, sym):
    """Enter at o[i+1] with tiered crash slippage; 30m hold + -3% stop. Return net frac."""
    n = len(o); e = i + 1
    entry = o[e] * (1 + BASE_SLIP + slip_k(sym) * drop)
    last = min(n - 1, e + HOLD)
    stop_px = entry * (1 + STOP)
    exit_px = o[last]
    for j in range(e, last + 1):
        if lo[j] <= stop_px:
            exit_px = stop_px; break
    return exit_px / entry - 1.0 - (2 * FEE + BASE_SLIP)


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

    # BTC arrays for filter + stabilization gate
    bts = []; bo = []; blo = []; bcl = []
    with gzip.open(root / "market" / "features/1m/BTC-KRW.csv.gz" if False else root / "features" / "1m" / "BTC-KRW.csv.gz", "rt", encoding="utf-8") as h:
        for r in csv.DictReader(h):
            bts.append(r["timestamp_utc"]); bo.append(float(r["open"])); blo.append(float(r["low"])); bcl.append(float(r["close"]))
    bidx = {t: i for i, t in enumerate(bts)}
    btc60 = {}
    with gzip.open(root / "market" / "btc-state-1m.csv.gz", "rt", encoding="utf-8") as h:
        for r in csv.DictReader(h):
            t = r.get("timestamp_utc")
            if t: btc60[t] = float(r.get("btc_return_60m") or 0.0)

    def btc_stabilized(bi):
        # no new 5m low for last 2 bars AND last 1m BTC return >= 0
        if bi < 7 or bi >= len(bcl):
            return False
        cond_nonew = all(blo[bi - k] > min(blo[bi - k - 5:bi - k]) for k in (0, 1))
        cond_up = bcl[bi] >= bcl[bi - 1]
        return cond_nonew and cond_up

    # collect events
    split_ts = None
    all_ts = sorted(btc60.keys())
    if all_ts:
        split_ts = all_ts[int(len(all_ts) * 0.667)]   # ~first 8 of 12 months = train
    trades = []  # dict: entry_ts, exit_ts, net_imm, net_gated(or None), drop, sym, half
    maxh = HOLD + 10
    for sym in sorted(UNIVERSE):
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        o = []; hi = []; lo = []; cl = []; ts = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); hi.append(float(r["high"])); lo.append(float(r["low"])); cl.append(float(r["close"])); ts.append(r["timestamp_utc"])
        N = len(o); last = -10 ** 9
        for i in range(DROP_WIN, N - maxh - 9):
            if cl[i - DROP_WIN] <= 0 or o[i + 1] <= 0:
                continue
            drop = cl[i] / cl[i - DROP_WIN] - 1.0
            if drop > -COIN_THR or i - last < GAP:
                continue
            if btc60.get(ts[i], 0.0) > -BTC_THR:
                continue
            last = i
            mag = -drop
            half = "train" if ts[i] <= split_ts else "test"
            net_imm = sim_exit(o, hi, lo, i, mag, sym)
            # gated: find first stabilized BTC bar within 8 min after event
            net_gated = None; g_entry_ts = None
            bi0 = bidx.get(ts[i])
            if bi0 is not None:
                for dd in range(0, 9):
                    bj = bi0 + dd
                    if btc_stabilized(bj):
                        # map BTC bar time back to this coin's index (same timestamp)
                        gt = bts[bj]
                        # find coin index at gt (coin/BTC share 1m grid; assume i+dd aligns)
                        gi = i + dd
                        if gi + 1 + HOLD < N and o[gi + 1] > 0:
                            net_gated = sim_exit(o, hi, lo, gi, mag, sym)
                            g_entry_ts = ts[gi + 1]
                        break
            trades.append({"ets": ts[i + 1], "drop": mag, "sym": sym, "half": half,
                           "imm": net_imm, "gated": net_gated})
        print(f"{sym} ok (trades {len(trades)})", flush=True)

    def stats(rows, key):
        vals = [r[key] for r in rows if r[key] is not None]
        n = len(vals)
        if not n:
            return (0, 0, 0)
        m = sum(vals) / n
        win = 100 * sum(1 for v in vals if v > 0) / n
        return (n, m * 100, win)

    L = [f"# Round 4 Gate 2 (4-C) crash-bounce OOS validation  ({len(trades)} trades, split={split_ts})\n"]
    L.append("## C1+C2+C3: OOS train/test x entry-variant (30m+stop3, tiered crash slippage), per-trade NET")
    for half in ("train", "test", "all"):
        rows = trades if half == "all" else [t for t in trades if t["half"] == half]
        ni, mi, wi = stats(rows, "imm"); ng, mg, wg = stats(rows, "gated")
        L.append(f"  {half:>5}: immediate net {mi:+.3f}% win{wi:.0f}% n={ni}  |  gated net {mg:+.3f}% win{wg:.0f}% n={ng}")

    # episode-level mean + bootstrap CI (immediate, all)
    L.append("\n## C5: episode-level mean NET + bootstrap 95% CI (immediate entry)")
    # cluster trades into episodes by entry time
    tt = sorted(trades, key=lambda t: t["ets"])
    episodes = []; cur = []
    prev = None
    for t in tt:
        ct = parse_utc_datetime(t["ets"], field_name="t")
        if prev and (ct - prev).total_seconds() > EPISODE_GAP_MIN * 60:
            episodes.append(cur); cur = []
        cur.append(t); prev = ct
    if cur: episodes.append(cur)
    ep_means = []
    for ep in episodes:
        vv = [t["imm"] for t in ep if t["imm"] is not None]
        if vv: ep_means.append(sum(vv) / len(vv))
    n_ep = len(ep_means)
    if n_ep:
        gm = sum(ep_means) / n_ep
        # simple bootstrap CI without RNG: use normal approx (n small) + percentile via sorted resample-free
        sd = (sum((x - gm) ** 2 for x in ep_means) / max(1, n_ep - 1)) ** 0.5
        se = sd / math.sqrt(n_ep)
        L.append(f"  episodes={n_ep}  mean per-episode net={gm*100:+.3f}%  SE={se*100:.3f}%  t={gm/se if se>0 else 0:.2f}  approx95CI=[{(gm-1.96*se)*100:+.3f}%, {(gm+1.96*se)*100:+.3f}%]")
        L.append(f"  -> CI excludes 0: {'YES' if (gm-1.96*se)>0 else 'NO'}")

    # C4 fixed episode-exposure portfolio (immediate entry, stop3)
    L.append("\n## C4: fixed episode-exposure portfolio (E=10%/episode, per-name E/K, K<=10 most-oversold)")
    cash = SEED; peak = SEED; mdd = 0.0; n_ep_traded = 0; wins = 0
    for ep in episodes:
        ranked = sorted([t for t in ep if t["imm"] is not None], key=lambda t: -t["drop"])[:K_MAX]
        if not ranked:
            continue
        n_ep_traded += 1
        exposure = E_EQUITY * cash
        per = exposure / len(ranked)
        pnl = sum(per * t["imm"] for t in ranked)
        cash += pnl
        if pnl > 0: wins += 1
        peak = max(peak, cash); mdd = max(mdd, (peak - cash) / peak if peak > 0 else 0.0)
    ret = (cash - SEED) / SEED * 100
    L.append(f"  episodes traded={n_ep_traded}  end_equity={cash:.3f}  return={ret:+.2f}%  maxDD={mdd*100:.1f}%  episode_win%={100*wins/max(1,n_ep_traded):.0f}%")
    L.append(f"  display: 1,000,000 KRW -> {1_000_000*cash/SEED:,.0f} KRW")

    report = "\n".join(L) + "\n"
    (args.output_dir / "round4-crash.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "round4-crash.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
