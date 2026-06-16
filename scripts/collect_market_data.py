#!/usr/bin/env python
"""Multi-year market-data collector (implements docs/specs/market-data-collection-schema.md).

Staged, resumable, atomic, fail-closed. Stages (run in order):
  universe     -> build point-in-time universe (top-50 quote-vol + majors), perp map, listing dates
  daily-spot   -> Binance spot 1d klines per symbol from listing (~10y)
  daily-perp   -> Binance USDT-M perp 1d klines per symbol (where a perp exists)
  funding      -> Binance perp funding-rate history (8h) per symbol
Later stages (oi / 1m-spot / 1m-perp / upbit) added once daily lands.

All timestamps UTC ISO-8601; timestamp_utc = bar OPEN; close_time_utc = bar END.
is_real = genuine traded bar (trades>0). NO fabricated bars are ever written.
Output under data/runtime/market-data/ (git-ignored). ASCII logs.
"""
from __future__ import annotations
import argparse, csv, datetime, gzip, io, json, os, sys, time, urllib.request, urllib.parse
from pathlib import Path

SPOT = "https://api.binance.com"
FAPI = "https://fapi.binance.com"
MAJORS = ("BTC", "ETH")
STABLES = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "BUSD", "EUR", "GBP", "AEUR",
           "USD1", "RLUSD", "USDE", "USTC", "GUSD", "PYUSD"}
N_UNIVERSE = 50
EPOCH0 = 0


def _p(msg):
    print(str(msg).encode("ascii", "replace").decode("ascii"), flush=True)


def http(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def iso(ms):
    return datetime.datetime.utcfromtimestamp(ms / 1000).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_csvgz(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=1, mtime=0) as gz:
        w = io.TextIOWrapper(gz, encoding="utf-8", newline="")
        cw = csv.writer(w); cw.writerow(header); cw.writerows(rows); w.flush()
    tmp.write_bytes(buf.getvalue())
    os.replace(tmp, path)


KLINE_HEADER = ["symbol", "venue", "instrument", "interval", "timestamp_utc", "close_time_utc",
                "open", "high", "low", "close", "volume", "quote_volume", "trades",
                "taker_buy_base", "taker_buy_quote", "is_real", "source", "fetched_at_utc"]


def kline_rows(sym, venue, instrument, interval, data, fetched):
    src = f"{venue}:{instrument}:klines:{interval}"
    out = []
    for k in data:
        trades = int(k[8])
        out.append([sym, venue, instrument, interval, iso(k[0]), iso(k[6]),
                    k[1], k[2], k[3], k[4], k[5], k[7], trades, k[9], k[10],
                    "true" if trades > 0 else "false", src, fetched])
    return out


def paginate_klines(base, path_tmpl, sym, interval, start_ms, fetched, sleep=0.12):
    """Generic Binance kline pagination. Returns list of raw kline arrays."""
    out = []; start = start_ms; end = int(time.time() * 1000)
    while start < end:
        url = base + path_tmpl.format(sym=sym, interval=interval, start=start)
        try:
            data = http(url)
        except Exception as e:
            print(f"    {sym} {interval} ERR @ {iso(start)}: {e}", flush=True)
            time.sleep(2.0); continue
        if not data:
            break
        out.extend(data)
        nxt = data[-1][0] + 1
        if nxt <= start:
            break
        start = nxt
        if len(data) < 1000:
            break
        time.sleep(sleep)
    return out


def now_iso():
    return datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def stage_universe(root: Path):
    fetched = now_iso()
    # spot symbols + perp symbols
    spot_info = http(SPOT + "/api/v3/exchangeInfo")
    spot_syms = {s["symbol"] for s in spot_info["symbols"]
                 if s["status"] == "TRADING" and s["quoteAsset"] == "USDT"}
    perp_info = http(FAPI + "/fapi/v1/exchangeInfo")
    perp_syms = {s["symbol"] for s in perp_info["symbols"]
                 if s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING"
                 and s.get("quoteAsset") == "USDT"}
    # rank by 24h quote volume
    tickers = http(SPOT + "/api/v3/ticker/24hr")
    ranked = []
    for t in tickers:
        s = t["symbol"]
        if s not in spot_syms or not s.endswith("USDT"):
            continue
        base = s[:-4]
        if not (base.isascii() and base.isalnum() and len(base) >= 2):
            continue
        if base in STABLES or any(x in base for x in ("UPUSDT", "DOWNUSDT", "BULL", "BEAR")):
            continue
        ranked.append((base, s, float(t.get("quoteVolume") or 0.0)))
    ranked.sort(key=lambda x: -x[2])
    # Two-quota selection: current top-N by volume (tradeable-now) PLUS a long-history
    # core (coins listed <= cutoff) so the multi-cycle backtest has basket breadth in
    # 2018-2022, not just BTC/ETH. Scan down the volume ranking, fetching listing dates.
    LONG_CUTOFF = "2021-01-01"; LONG_ADD = 25; SCAN_CAP = 260
    listing_cache = {}
    def listing_of(spot_s):
        if spot_s in listing_cache:
            return listing_cache[spot_s]
        lst = None
        try:
            d = http(SPOT + f"/api/v3/klines?symbol={spot_s}&interval=1d&startTime=0&limit=1")
            if d:
                lst = iso(d[0][0])[:10]
        except Exception as e:
            _p(f"  listing {spot_s} ERR {e}")
        listing_cache[spot_s] = lst; time.sleep(0.06); return lst
    chosen = []; seen = set(); reason = {}
    for b in MAJORS:
        chosen.append(b); seen.add(b); reason[b] = "major"
    topn = 0; longn = 0
    for base, s, qv in ranked[:SCAN_CAP]:
        if base in seen:
            continue
        take = False; why = None
        if topn < N_UNIVERSE - len(MAJORS):
            take = True; why = "topN_quote_volume"; topn += 1
        elif longn < LONG_ADD:
            lst = listing_of(base + "USDT")
            if lst and lst <= LONG_CUTOFF:
                take = True; why = "long_history_core"; longn += 1
        if take:
            chosen.append(base); seen.add(base); reason[base] = why
        if topn >= N_UNIVERSE - len(MAJORS) and longn >= LONG_ADD:
            break
    # build records
    symbols = []
    for base in chosen:
        spot_s = base + "USDT"
        listing = listing_of(spot_s)
        perp_s = base + "USDT" if (base + "USDT") in perp_syms else None
        symbols.append({"base": base, "quote": "USDT", "binance_spot": spot_s,
                        "binance_perp": perp_s, "upbit_krw": f"KRW-{base}",
                        "listing_date_utc": listing, "delisting_date_utc": None,
                        "included_reason": reason[base]})
        _p(f"  {base}: perp={perp_s} listing={listing} [{reason[base]}]")
    uni = {"universe_id": "binance-top50-majors", "as_of_utc": fetched,
           "selection_rule": "top50_quote_volume + always(BTC,ETH) + long_history_core(listed<=2021,+25)",
           "n": len(symbols), "schema_version": 1, "symbols": symbols}
    out = root / "universe" / "binance-top50-majors.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(uni, indent=2), encoding="utf-8")
    n_perp = sum(1 for s in symbols if s["binance_perp"])
    print(f"WROTE {out}  ({len(symbols)} symbols, {n_perp} with perp)")


def load_universe(root):
    return json.loads((root / "universe" / "binance-top50-majors.json").read_text(encoding="utf-8"))


def stage_daily(root, instrument):
    uni = load_universe(root)
    fetched = now_iso()
    base_url = SPOT if instrument == "spot" else FAPI
    kpath = "/api/v3/klines?symbol={sym}&interval={interval}&startTime={start}&limit=1000" if instrument == "spot" \
            else "/fapi/v1/klines?symbol={sym}&interval={interval}&startTime={start}&limit=1000"
    for i, s in enumerate(uni["symbols"], 1):
        sym = s["binance_spot"] if instrument == "spot" else s["binance_perp"]
        if not sym:
            continue
        outp = root / "binance" / instrument / "1d" / f"{sym}.csv.gz"
        if outp.exists():
            print(f"[{i}/{uni['n']}] {sym} 1d {instrument} exists, skip", flush=True)
            continue
        data = paginate_klines(base_url, kpath, sym, "1d", EPOCH0, fetched)
        rows = kline_rows(sym, "binance", instrument, "1d", data, fetched)
        if rows:
            atomic_write_csvgz(outp, KLINE_HEADER, rows)
        print(f"[{i}/{uni['n']}] {sym} 1d {instrument}: {len(rows)} bars", flush=True)


def stage_funding(root):
    uni = load_universe(root)
    fetched = now_iso()
    hdr = ["symbol", "venue", "funding_time_utc", "funding_rate", "mark_price", "source", "fetched_at_utc"]
    for i, s in enumerate(uni["symbols"], 1):
        sym = s["binance_perp"]
        if not sym:
            continue
        outp = root / "binance" / "funding" / f"{sym}.csv.gz"
        if outp.exists():
            print(f"[{i}/{uni['n']}] {sym} funding exists, skip", flush=True)
            continue
        rows = []; start = 1567296000000; end = int(time.time() * 1000)   # 2019-09-01 (perp launch; startTime=0 is ignored by funding API)
        while start < end:
            url = FAPI + f"/fapi/v1/fundingRate?symbol={sym}&startTime={start}&limit=1000"
            try:
                d = http(url)
            except Exception as e:
                print(f"    {sym} funding ERR {e}", flush=True); time.sleep(2.0); continue
            if not d:
                break
            for f in d:
                rows.append([sym, "binance", iso(f["fundingTime"]), f["fundingRate"],
                             f.get("markPrice", ""), "binance:perp:fundingRate", fetched])
            nxt = d[-1]["fundingTime"] + 1
            if nxt <= start:
                break
            start = nxt
            if len(d) < 1000:
                break
            time.sleep(0.12)
        if rows:
            atomic_write_csvgz(outp, hdr, rows)
        print(f"[{i}/{uni['n']}] {sym} funding: {len(rows)} rows", flush=True)


def months_back(n):
    """List of (year, month) for the last n COMPLETE months, oldest first."""
    now = datetime.datetime.utcnow()
    y, m = now.year, now.month
    out = []
    # start from previous month (current month incomplete)
    m -= 1
    if m == 0:
        y -= 1; m = 12
    for _ in range(n):
        out.append((y, m))
        m -= 1
        if m == 0:
            y -= 1; m = 12
    return list(reversed(out))


def stage_1m_spot(root, n_months=36):
    """Binance 1m spot via data.binance.vision monthly zips. Resumable per shard."""
    import zipfile
    uni = load_universe(root)
    fetched = now_iso()
    months = months_back(n_months)
    for i, s in enumerate(uni["symbols"], 1):
        sym = s["binance_spot"]
        listing = s.get("listing_date_utc") or "2017-01"
        for (yy, mm) in months:
            ym = f"{yy:04d}-{mm:02d}"
            if listing[:7] > ym:
                continue
            outp = root / "binance" / "spot" / "1m" / sym / f"{sym}-1m-{ym}.csv.gz"
            if outp.exists():
                continue
            url = (f"https://data.binance.vision/data/spot/monthly/klines/"
                   f"{sym}/1m/{sym}-1m-{ym}.zip")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
            except Exception as e:
                _p(f"    {sym} {ym} miss ({e})")
                continue
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw))
                name = zf.namelist()[0]
                txt = zf.read(name).decode("utf-8")
            except Exception as e:
                _p(f"    {sym} {ym} unzip ERR {e}")
                continue
            rows = []
            for line in txt.splitlines():
                p = line.split(",")
                if not p or not p[0] or not (p[0][0].isdigit()):
                    continue
                ot = int(p[0]); ct = int(p[6])
                if ot > 1_000_000_000_000_000:   # microseconds -> ms
                    ot //= 1000; ct //= 1000
                trades = int(float(p[8]))
                rows.append([sym, "binance", "spot", "1m", iso(ot), iso(ct),
                             p[1], p[2], p[3], p[4], p[5], p[7], trades, p[9], p[10],
                             "true" if trades > 0 else "false", "binance.vision:spot:1m", fetched])
            if rows:
                atomic_write_csvgz(outp, KLINE_HEADER, rows)
            time.sleep(0.05)
        _p(f"[{i}/{uni['n']}] {sym} 1m spot done")


def stage_1m_perp(root, n_months=80):
    """Binance USDT-M PERP 1m via data.binance.vision futures dumps. Resumable per shard."""
    import zipfile
    uni = load_universe(root)
    fetched = now_iso()
    months = months_back(n_months)
    for i, s in enumerate(uni["symbols"], 1):
        sym = s["binance_perp"]
        if not sym:
            continue
        listing = s.get("listing_date_utc") or "2019-09"
        for (yy, mm) in months:
            ym = f"{yy:04d}-{mm:02d}"
            if ym < "2019-09":
                continue
            outp = root / "binance" / "perp" / "1m" / sym / f"{sym}-1m-{ym}.csv.gz"
            if outp.exists():
                continue
            url = (f"https://data.binance.vision/data/futures/um/monthly/klines/"
                   f"{sym}/1m/{sym}-1m-{ym}.zip")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
            except Exception as e:
                _p(f"    {sym} {ym} miss ({e})")
                continue
            try:
                zf = zipfile.ZipFile(io.BytesIO(raw)); txt = zf.read(zf.namelist()[0]).decode("utf-8")
            except Exception as e:
                _p(f"    {sym} {ym} unzip ERR {e}"); continue
            rows = []
            for line in txt.splitlines():
                p = line.split(",")
                if not p or not p[0] or not p[0][0].isdigit():
                    continue
                ot = int(p[0]); ct = int(p[6])
                if ot > 1_000_000_000_000_000:
                    ot //= 1000; ct //= 1000
                trades = int(float(p[8]))
                rows.append([sym, "binance", "perp", "1m", iso(ot), iso(ct),
                             p[1], p[2], p[3], p[4], p[5], p[7], trades, p[9], p[10],
                             "true" if trades > 0 else "false", "binance.vision:perp:1m", fetched])
            if rows:
                atomic_write_csvgz(outp, KLINE_HEADER, rows)
            time.sleep(0.05)
        _p(f"[{i}/{uni['n']}] {sym} 1m perp done")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("data/runtime/market-data"))
    ap.add_argument("--stage", required=True,
                    choices=["universe", "daily-spot", "daily-perp", "funding", "1m-spot", "1m-perp"])
    ap.add_argument("--months", type=int, default=36, help="1m lookback months")
    args = ap.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    if args.stage == "universe":
        stage_universe(args.root)
    elif args.stage == "daily-spot":
        stage_daily(args.root, "spot")
    elif args.stage == "daily-perp":
        stage_daily(args.root, "perp")
    elif args.stage == "funding":
        stage_funding(args.root)
    elif args.stage == "1m-spot":
        stage_1m_spot(args.root, args.months)
    elif args.stage == "1m-perp":
        stage_1m_perp(args.root, args.months)
    return 0


if __name__ == "__main__":
    sys.exit(main())
