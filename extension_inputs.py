"""Fetch public, read-only market inputs for the frozen extension."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np
import pandas as pd

from backtest import write_hourly
from market import DATA, lending_rates, read_json, volatility

VISION = "https://data.binance.vision/data"
COINGECKO = "https://api.coingecko.com/api/v3/coins"
LLAMA = "https://yields.llama.fi/chart/7e0661bf-8cf3-45e6-9424-31916d4c7b84"
ASSETS = {"ETHUSDT": "ethereum", "BTCUSDT": "bitcoin"}
STEMS = {
    "spot": "spot/{frequency}/klines/{symbol}/1h/{symbol}-1h",
    "perp": "futures/um/{frequency}/klines/{symbol}/1h/{symbol}-1h",
    "mark": "futures/um/{frequency}/markPriceKlines/{symbol}/1h/{symbol}-1h",
}


def fetch(url, cache):
    if cache.is_file():
        return cache.read_bytes()
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=22) as answer:
        body = answer.read()
    cache.write_bytes(body)
    return body


def bars(raw, kind):
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.namelist()
        if len(entries) != 1:
            raise ValueError("Expected one Binance CSV per archive")
        with archive.open(entries[0]) as handle:
            fields = pd.read_csv(handle, header=None, usecols=[0, 1, 2, 3], dtype=str)
    fields = fields.loc[fields[0].ne("open_time")].copy()
    stamp = fields[0].astype("int64")
    ms = stamp.where(stamp < 10**14, stamp // 1000)
    frame = fields[[1, 2, 3]].astype(float)
    frame.index = pd.to_datetime(ms, unit="ms", utc=True)
    frame.columns = [f"{kind}_open", f"{kind}_high", f"{kind}_low"]
    if not frame.index.is_unique or not np.isfinite(frame.to_numpy()).all():
        raise ValueError("Invalid hourly candles")
    if (frame.iloc[:, 2] <= 0).any() or (
        (frame.iloc[:, 1] < frame.iloc[:, 0]) | (frame.iloc[:, 2] > frame.iloc[:, 0])
    ).any():
        raise ValueError("Hourly open outside candle range")
    return frame


def settlement(raw, from_archive):
    if from_archive:
        table = pd.read_csv(BytesIO(raw), compression="zip")
        timestamps = table["calc_time"]
        values = table["last_funding_rate"]
    else:
        table = pd.DataFrame(json.loads(raw))
        timestamps = table["fundingTime"]
        values = table["fundingRate"]
    timestamp = pd.DatetimeIndex(pd.to_datetime(timestamps, unit="ms", utc=True))
    hour = timestamp.round("h")
    if not hour.is_unique or (abs(hour - timestamp) > pd.Timedelta(seconds=30)).any():
        raise ValueError("Invalid funding timestamps")
    return pd.Series(values.astype(float).to_numpy(), index=hour, name="funding")


def collect_folder(cache, root=DATA / "extension"):
    protocol = read_json(root / "protocol.json")
    first = pd.Timestamp(protocol["new_start_utc"])
    end = pd.Timestamp(protocol["target_end_utc"])
    begin = pd.Timestamp("2026-11-01", tz="UTC")
    cache.mkdir(parents=True, exist_ok=True)
    requests = {}
    for symbol, coin in ASSETS.items():
        for kind, stem in STEMS.items():
            monthly = stem.format(frequency="monthly", symbol=symbol)
            requests[(symbol, kind, "2026-11")] = f"{VISION}/{monthly}-2026-11.zip"
            daily = stem.format(frequency="daily", symbol=symbol)
            for day in pd.date_range("2026-12-01", end.date(), freq="D"):
                label = str(day.date())
                requests[(symbol, kind, label)] = f"{VISION}/{daily}-{label}.zip"
        monthly = f"{VISION}/futures/um/monthly/fundingRate/{symbol}/{symbol}-fundingRate-2026-11.zip"
        start_ms = int(pd.Timestamp("2026-12-01", tz="UTC").timestamp()) * 1000
        end_ms = int((end + pd.Timedelta(hours=1)).timestamp()) * 1000 - 1
        requests[(symbol, "funding", "2026-11")] = monthly
        requests[(symbol, "funding", "december")] = (
            f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={symbol}"
            f"&startTime={start_ms}&endTime={end_ms}&limit=1000"
        )
        requests[(symbol, "coingecko", "daily")] = (
            f"{COINGECKO}/{coin}/market_chart?vs_currency=usd&days=365"
        )
    requests[("AAVE", "defillama", "daily")] = LLAMA

    def retrieve(item):
        key, url = item
        try:
            raw = fetch(url, cache / ("_".join(key) + (".zip" if url.endswith(".zip") else ".json")))
            return key, raw
        except HTTPError as error:
            if error.code != 404 or key[1] not in STEMS or len(key[2]) != 10:
                raise
            return key, None

    with ThreadPoolExecutor(max_workers=14) as pool:
        raw = dict(pool.map(retrieve, requests.items()))
    aave_rows = json.loads(raw[("AAVE", "defillama", "daily")])["data"]
    aave_rows = [row for row in aave_rows if "2026-10-29" <= row["timestamp"][:10] <= str(end.date())]
    frames = {}
    for symbol, coin in ASSETS.items():
        components = []
        for kind in STEMS:
            frames_for_kind = [bars(value, kind) for key, value in raw.items()
                               if key[:2] == (symbol, kind) and value is not None]
            components.append(pd.concat(frames_for_kind).sort_index())
        funding = pd.concat([
            settlement(raw[(symbol, "funding", "2026-11")], True),
            settlement(raw[(symbol, "funding", "december")], False),
        ]).sort_index()
        grid = pd.date_range(begin, end, freq="h")
        market = pd.concat(components, axis=1).reindex(grid)
        expected = market.index.hour % 8 == 0
        # Treat an absent settlement as missing coverage, never as a zero rate.
        market["funding"] = funding.reindex(grid).where(expected, 0.0)
        prices = json.loads(raw[(symbol, "coingecko", "daily")])["prices"]
        frozen_name = DATA / f"source/cg_{coin}.json"
        if frozen_name.exists():
            previous = read_json(frozen_name)["prices"]
        else:
            previous = []
        cutoff = int(first.timestamp() * 1000)
        combined = {ts: px for ts, px in prices}
        combined.update((ts, px) for ts, px in previous if ts < cutoff)
        latest = [[ts, px] for ts, px in sorted(combined.items()) if (
            int((begin - pd.Timedelta(days=16)).timestamp() * 1000) <= ts
            <= int(end.timestamp() * 1000) and ts % 86_400_000 == 0
        )]
        market["vol"] = volatility(latest, grid)
        market = market.join(lending_rates(aave_rows, grid))
        frames[symbol] = market
        (root / f"{symbol.lower()}_coingecko.json").write_text(json.dumps(latest) + "\n")

    candidate_days = pd.date_range(first.normalize(), end.normalize(), freq="D")
    eligible = []
    for day in candidate_days:
        index = pd.date_range(day, periods=24, freq="h")
        if any(f.reindex(index).isna().any().any() for f in frames.values()):
            break
        eligible.append(day)
    if not eligible:
        raise ValueError("No jointly covered complete day in the frozen period")
    last = eligible[-1] + pd.Timedelta(hours=23)
    for symbol, frame in frames.items():
        actual = frame.loc[:last]
        warmup = actual.loc[first - pd.Timedelta(days=14):]
        warmup.index.name = "timestamp"
        if warmup.isna().any().any():
            raise ValueError(f"Missing warm-up coverage for {symbol}")
        write_hourly(warmup, root / f"{symbol.lower()}.csv.gz")
    (root / "aave_apy.json").write_text(json.dumps(aave_rows, indent=2) + "\n")
    manifest = {
        "start": str(first), "end": str(last), "complete_days": len(eligible),
        "feeds": [{"url": url, "sha256": sha256(raw[key]).hexdigest() if raw[key] else None}
                  for key, url in requests.items()],
    }
    (root / "market_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Frozen coverage: {first} to {last} ({len(eligible)} days)")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    options = parser.parse_args()
    collect_folder(options.cache)
