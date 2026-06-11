#!/usr/bin/env python
"""Hypothesis round 3 — risk / portfolio realism for the market-wide fast-drop
reversal (entry: coin 15m drop>=2.5% AND BTC 60m<=-2%).

For each filtered event we simulate the real price-path exit under several rules
(fixed hold, fixed+stop, trailing, retracement target) with CRASH-SCALED entry
slippage (extra = 0.10 x drop). Then: (1) per-trade net distribution / tail,
(2) exit-variant comparison, (3) episode clustering (how many coins fire at once),
(4) single-account portfolio backtest with concurrency caps -> total return, max
drawdown, equity. ASCII output.
"""
from __future__ import annotations
import argparse, csv, gzip, json, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from corini.realistic_artifacts import parse_utc_datetime, validate_artifact_manifest

DROP_WIN = 15
FEE = 0.001          # one-way
BASE_SLIP = 0.0005   # one-way base slippage
CRASH_K = 0.10       # extra entry slippage = CRASH_K * drop_magnitude
SEED = 100.0
DISPLAY = 1_000_000.0
POSITION = 25.0
UNIVERSE = ("ETH-KRW XRP-KRW SOL-KRW DOGE-KRW ADA-KRW AVAX-KRW LINK-KRW DOT-KRW TRX-KRW POL-KRW "
            "ATOM-KRW NEAR-KRW APT-KRW ARB-KRW SUI-KRW SEI-KRW INJ-KRW TIA-KRW LTC-KRW BCH-KRW "
            "ETC-KRW XLM-KRW HBAR-KRW ALGO-KRW VET-KRW SAND-KRW AAVE-KRW STX-KRW IMX-KRW GRT-KRW SHIB-KRW")


def sim_exit(o, hi, lo, cl, i, drop, rule, max_hold):
    """Return (net_return_fraction, hold_min, reason). Entry at open[i+1] with
    crash-scaled slippage; cost = round-trip fee+slippage."""
    n = len(o)
    e = i + 1
    entry = o[e]
    crash_slip = BASE_SLIP + CRASH_K * drop  # drop is magnitude (positive)
    entry_fill = entry * (1 + crash_slip)
    last = min(n - 1, e + max_hold)
    stop = float(rule.get("stop", -0.99))
    trail = rule.get("trail")
    target = rule.get("retrace")  # fraction of drop to recover
    stop_px = entry_fill * (1 + stop)
    tgt_px = entry_fill * (1 + (target * drop)) if target else None
    peak = entry_fill
    exit_px = o[last]; reason = "hold"; hold = last - e
    for j in range(e, last + 1):
        if lo[j] <= stop_px:
            exit_px = stop_px; reason = "stop"; hold = j - e; break
        if trail is not None and j > e:
            tp = peak * (1 - trail)
            if lo[j] <= tp:
                exit_px = tp; reason = "trail"; hold = j - e; break
        if tgt_px is not None and hi[j] >= tgt_px:
            exit_px = tgt_px; reason = "target"; hold = j - e; break
        if hi[j] > peak: peak = hi[j]
    gross = exit_px / entry_fill - 1.0
    net = gross - (2 * FEE + BASE_SLIP)  # exit slippage+fees (entry slip already in fill)
    return net, hold, reason


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest-path", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--coin-thr", type=float, default=0.025)
    ap.add_argument("--btc-thr", type=float, default=0.02)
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

    EXITS = {
        "fix30": {"max_hold": 30, "stop": -0.99},
        "fix30_stop3": {"max_hold": 30, "stop": -0.03},
        "fix60_stop4": {"max_hold": 60, "stop": -0.04},
        "trail2_stop4": {"max_hold": 60, "stop": -0.04, "trail": 0.02},
        "retrace30_stop3": {"max_hold": 60, "stop": -0.03, "retrace": 0.30},
    }
    trades = {k: [] for k in EXITS}          # per-exit list of net returns
    portfolio_events = []                    # (entry_ts, exit_ts, net) for the chosen exit
    chosen = "fix30_stop3"
    ev_ts_all = []
    maxh = max(r["max_hold"] for r in EXITS.values())
    for sym in args.universe.split():
        path = root / "features" / "1m" / f"{sym}.csv.gz"
        if not path.exists():
            continue
        o = []; hi = []; lo = []; cl = []; ts = []
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                o.append(float(r["open"])); hi.append(float(r["high"])); lo.append(float(r["low"])); cl.append(float(r["close"])); ts.append(r["timestamp_utc"])
        N = len(o); last = -10 ** 9
        for i in range(DROP_WIN, N - maxh - 2):
            if cl[i - DROP_WIN] <= 0 or o[i + 1] <= 0:
                continue
            drop = cl[i] / cl[i - DROP_WIN] - 1.0
            if drop > -args.coin_thr or i - last < DROP_WIN:
                continue
            if btc60.get(ts[i], 0.0) > -args.btc_thr:
                continue
            last = i
            mag = -drop
            for k, rule in EXITS.items():
                net, hold, reason = sim_exit(o, hi, lo, cl, i, mag, rule, rule["max_hold"])
                trades[k].append(net)
                if k == chosen:
                    exit_idx = min(N - 1, i + 1 + hold)
                    portfolio_events.append((ts[i + 1], ts[exit_idx], net, sym))
            ev_ts_all.append(ts[i])
        print(f"{sym} ok (events {len(ev_ts_all)})", flush=True)

    L = [f"# Round 3 risk/portfolio (entry coin15m<=-{args.coin_thr*100:.1f}% AND BTC60<=-{args.btc_thr*100:.1f}%, {len(ev_ts_all)} events)"]

    L.append("\n## Exit-variant comparison (per-trade net %, crash-scaled slippage)")
    L.append(f"{'exit':>16} {'n':>5} {'mean':>8} {'median':>8} {'win%':>6} {'worst':>8} {'p5':>8} {'best':>8}")
    for k in EXITS:
        v = sorted(trades[k]); n = len(v)
        if not n: continue
        mean = sum(v) / n * 100; med = statistics.median(v) * 100; win = 100 * sum(1 for x in v if x > 0) / n
        L.append(f"{k:>16} {n:>5} {mean:>+7.3f}% {med:>+7.3f}% {win:>5.0f}% {v[0]*100:>+7.2f}% {v[max(0,n//20)]*100:>+7.2f}% {v[-1]*100:>+7.2f}%")

    L.append("\n## Episode clustering (events grouped within 60m across coins)")
    tsl = sorted(parse_utc_datetime(t, field_name="t") for t in ev_ts_all)
    episodes = []; cur = []
    for t in tsl:
        if cur and (t - cur[-1]).total_seconds() > 3600:
            episodes.append(cur); cur = []
        cur.append(t)
    if cur: episodes.append(cur)
    sizes = sorted((len(e) for e in episodes), reverse=True)
    L.append(f"  distinct episodes={len(episodes)}  events={len(ev_ts_all)}  avg events/episode={len(ev_ts_all)/max(1,len(episodes)):.1f}")
    L.append(f"  biggest episodes (events): {sizes[:10]}")

    L.append(f"\n## Portfolio backtest (exit={chosen}, position={POSITION}, crash slippage) by concurrency cap")
    pe = sorted(portfolio_events, key=lambda e: e[0])
    # one merged event stream: exits (kind 0) before entries (kind 1) at same ts
    stream = []
    for k2, (entt, exitt, net, sym) in enumerate(pe):
        stream.append((entt, 1, k2)); stream.append((exitt, 0, k2))
    stream.sort(key=lambda x: (x[0], x[1]))
    L.append(f"{'cap':>6} {'taken':>6} {'rej%':>6} {'endEq':>9} {'return%':>9} {'maxDD%':>8} {'win%':>6} {'KRW(1M->)':>14}")
    for cap in (3, 5, 10, 999):
        cash = SEED; held = 0; peak = SEED; mdd = 0.0; taken = 0; rej = 0; wins = 0
        admitted = [False] * len(pe)
        for tstamp, kind, k2 in stream:
            if kind == 0:  # exit
                if admitted[k2]:
                    net = pe[k2][2]; cash += POSITION * net; held -= 1
                    if net > 0: wins += 1
                    peak = max(peak, cash); mdd = max(mdd, (peak - cash) / peak if peak > 0 else 0.0)
            else:          # entry admission
                if held < cap and cash > POSITION:
                    admitted[k2] = True; held += 1; taken += 1
                else:
                    rej += 1
        ret = (cash - SEED) / SEED * 100
        winp = 100 * wins / max(1, taken)
        L.append(f"{cap:>6} {taken:>6} {100*rej/max(1,taken+rej):>5.0f}% {cash:>9.3f} {ret:>+8.2f}% {mdd*100:>7.1f}% {winp:>5.0f}% {DISPLAY*cash/SEED:>14,.0f}")

    report = "\n".join(L) + "\n"
    (args.output_dir / "hyp-round3.md").write_text(report, encoding="utf-8")
    print("WROTE", args.output_dir / "hyp-round3.md")
    print(report.encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
