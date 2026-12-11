"""Freeze public Hyperliquid UETH spot, ETH perp and hourly funding observations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

from backtest import write_hourly
from market import DATA, HOUR

URL = "https://api.hyperliquid.xyz/info"
ROOT = DATA / "opportunities"
START = pd.Timestamp("2026-06-16T00:00:00Z")
END = pd.Timestamp("2026-12-10T23:00:00Z")


def fetch(payload, path):
    if path.exists():
        return path.read_bytes()
    request = Request(URL, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=35) as response:
        body = response.read()
    path.write_bytes(body)
    return body


def market_metadata(raw):
    metadata = json.loads(raw)
    names = {t["index"]: t["name"] for t in metadata["tokens"]}
    markets = [m for m in metadata["universe"]
               if [names[i] for i in m["tokens"]] == ["UETH", "USDC"]]
    if len(markets) != 1:
        raise ValueError("Expected one UETH/USDC spot market")
    return markets[0]


def frame_from_records(records, field, value, *, funding=False):
    frame = pd.DataFrame(records)
    timestamp = pd.DatetimeIndex(pd.to_datetime(frame[field], unit="ms", utc=True))
    hourly = timestamp.round("h")
    allowed = pd.Timedelta(seconds=5) if funding else pd.Timedelta(0)
    if (abs(hourly - timestamp) > allowed).any() or not hourly.is_unique:
        raise ValueError(f"Invalid or duplicated {value} timestamps")
    values = pd.to_numeric(frame[value]).to_numpy()
    if not np.isfinite(values).all() or (not funding and (values <= 0).any()):
        raise ValueError(f"Bad {value} data")
    return pd.Series(values, index=hourly).sort_index()


def collect(cache, output=ROOT):
    cache.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    metadata_query = {"type": "spotMeta"}
    metadata = fetch(metadata_query, cache / "spot_meta.json")
    spot = market_metadata(metadata)
    requests = []
    for i, start in enumerate(pd.date_range(START, END, freq="14D")):
        stop = min(end_time for end_time in (start + pd.Timedelta(days=14), END + HOUR))
        start_ms = int(start.timestamp() * 1000)
        stop_ms = int(stop.timestamp() * 1000) - 1
        for kind, coin in (("spot", spot["name"]), ("perp", "ETH"), ("funding", "ETH")):
            query = (
                {"type": "fundingHistory", "coin": coin, "startTime": start_ms, "endTime": stop_ms}
                if kind == "funding"
                else {"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h",
                                                         "startTime": start_ms, "endTime": stop_ms}}
            )
            requests.append((kind, i, query))

    def get(item):
        kind, i, query = item
        body = fetch(query, cache / f"{kind}_{i:02d}.json")
        return kind, query, body

    with ThreadPoolExecutor(max_workers=6) as pool:
        pages = list(pool.map(get, requests))
    rows = {kind: [] for kind in ("spot", "perp", "funding")}
    for name, _, body in pages:
        rows[name].extend(json.loads(body))
    spot_prices = frame_from_records(rows["spot"], "t", "o")
    perp_prices = frame_from_records(rows["perp"], "t", "o")
    rates = frame_from_records(rows["funding"], "time", "fundingRate", funding=True)
    clock = pd.date_range(START, END, freq="h")
    data = pd.DataFrame({"spot_open": spot_prices, "perp_open": perp_prices, "funding": rates}).reindex(clock)
    data.index.name = "timestamp"
    write_hourly(data, output / "hyperliquid_eth.csv.gz")
    manifest = {
        "endpoint": URL, "spot": {"market": spot["name"], "base": "UETH", "quote": "USDC"},
        "perpetual": "ETH", "start": str(START), "end": str(END),
        "missing_observations": data.isna().sum().to_dict(),
        "requests": [
            {"query": query, "sha256": sha256(body).hexdigest()}
            for query, body in [(metadata_query, metadata), *[(p, b) for _, p, b in pages]]
        ],
        "scope": "The close/open feed is trade prices. No independent hourly oracle or mark is in this extract.",
    }
    (output / "hyperliquid_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(manifest["spot"], manifest["missing_observations"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    collect(args.cache)
