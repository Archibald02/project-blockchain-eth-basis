"""Normalize the saved Binance Vision archives to the frozen hourly input."""
import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

START = '2025-12-01'
END = '2026-11-21 23:00'
MONTHS = ['2025-12'] + [f'2026-{m:02d}' for m in range(1, 12)]


def load_archives(folder, kind):
    frames = []
    files = []
    names = [f'{kind}-{month}.zip' for month in MONTHS]
    if kind == 'mark':
        names.append('mark-2026-06-29.zip')
    for name in names:
        path = folder / name
        frames.append(pd.read_csv(path, header=None, dtype=str, compression='zip'))
        files.append({'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    df = pd.concat(frames, ignore_index=True)
    df = df.loc[df[0].str.isdecimal()].copy()
    stamps = df[0].astype('int64')
    millis = stamps.where(stamps < 10**14, stamps // 1000)
    index = pd.to_datetime(millis, unit='ms', utc=True)
    df.index = index
    if not index.is_unique:
        raise ValueError(f'Duplicate timestamps in {kind}')
    return df.sort_index(), files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archives', type=Path, nargs='?', default=Path('data/binance_archives'))
    parser.add_argument('--output', type=Path, default=Path('data/market.csv.gz'))
    args = parser.parse_args()
    market = pd.DataFrame(index=pd.date_range(START, END, freq='h', tz='UTC'))
    manifest = []
    for kind in ('spot', 'perp', 'mark'):
        bars, files = load_archives(args.archives, kind)
        manifest.extend(files)
        market[f'{kind}_open'] = bars[1].astype(float)
    if market.isna().any().any() or (market.filter(like='_open') <= 0).any().any():
        raise ValueError('Missing or invalid market opens')
    rates, files = load_archives(args.archives, 'funding')
    manifest.extend(files)
    funding_hour = rates.index.round('h')
    offset = abs(rates.index - funding_hour)
    if offset.max() > pd.Timedelta(seconds=30) or not funding_hour.is_unique:
        raise ValueError('Unexpected funding timestamps')
    rates['offset_ms'] = (rates.index - funding_hour).total_seconds() * 1000
    rates.index = funding_hour
    rates = rates.loc[market.index[0]:market.index[-1]]
    interval = rates[1].astype(int)
    gaps = rates.index.to_series().diff().dt.total_seconds() / 3600
    if not gaps.iloc[1:].eq(interval.iloc[1:]).all():
        raise ValueError('Funding interval and observed gaps differ')
    market['funding'] = rates[2].astype(float).reindex(market.index, fill_value=0.0)
    market['funding_event'] = market.index.isin(rates.index).astype(int)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    market.to_csv(args.output, index_label='timestamp', compression={'method': 'gzip', 'mtime': 0})
    args.output.with_name('market_manifest.json').write_text(json.dumps({
        'hours': len(market), 'funding_events': len(rates),
        'funding_intervals_hours': {str(k): int(v) for k, v in interval.value_counts().items()},
        'maximum_absolute_funding_offset_ms': float(rates['offset_ms'].abs().max()),
        'archives': manifest,
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
