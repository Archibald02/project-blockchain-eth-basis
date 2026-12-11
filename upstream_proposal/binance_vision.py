"""Read local Binance Vision archives into an aligned hourly market frame."""
from collections.abc import Sequence
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd


def _read_csv(path: Path, width: int, header: str) -> pd.DataFrame:
    with ZipFile(path) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        if len(entries) != 1 or not entries[0].filename.endswith(".csv"):
            raise ValueError(f"{path}: expected exactly one CSV")
        with archive.open(entries[0]) as handle:
            raw = pd.read_csv(handle, header=None, usecols=range(width), dtype=str)
    if raw.iloc[0, 0] == header:
        raw = raw.iloc[1:]
    return raw


def _time(raw: pd.Series) -> pd.DatetimeIndex:
    if not raw.str.fullmatch(r"[0-9]{13}|[0-9]{16}", na=False).all():
        raise ValueError("Binance timestamps must be epoch milliseconds or microseconds")
    integers = raw.astype("int64")
    milliseconds = integers.where(integers < 10**14, integers // 1000)
    return pd.DatetimeIndex(pd.to_datetime(milliseconds, unit="ms", utc=True))


def _read_series(paths: Sequence[Path], *, funding: bool) -> pd.Series:
    if not paths:
        raise ValueError("At least one archive is required per feed")
    rows = []
    for path in paths:
        width, header = (3, "calc_time") if funding else (2, "open_time")
        raw = _read_csv(path, width, header)
        time = _time(raw[0])
        hourly = time.round("h")
        allowed = pd.Timedelta(seconds=30) if funding else pd.Timedelta(0)
        if (abs(time - hourly) > allowed).any():
            raise ValueError(f"{path}: timestamps do not match hourly boundaries")
        values = pd.to_numeric(raw[width - 1]).to_numpy(dtype=float)
        if not np.isfinite(values).all() or (not funding and (values <= 0).any()):
            raise ValueError(f"{path}: invalid archive values")
        rows.append(pd.Series(values, index=hourly))
    series = pd.concat(rows).sort_index()
    if not series.index.is_unique:
        raise ValueError("Duplicate archive hours after timestamp normalization")
    return series


def load_binance_vision_hourly(
    *,
    spot: Sequence[Path],
    perpetual: Sequence[Path],
    mark: Sequence[Path],
    funding: Sequence[Path],
    start: pd.Timestamp,
    end: pd.Timestamp,
    funding_schedule: pd.DatetimeIndex,
) -> pd.DataFrame:
    """Align archived Binance spot, perpetual and mark opens with settled funding.

    The inclusive start and end must be UTC hours. Specify the actual funding
    schedule for the selected symbol and period, including any interval changes.
    A missing scheduled settlement raises, while a non-settlement hour has a
    zero rate. This function reads caller-provided ZIPs and performs no downloads.
    """
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if (
        start.tz is None or end.tz is None
        or start != start.floor("h") or end != end.floor("h") or start > end
    ):
        raise ValueError("Expected ordered timezone-aware whole hours")
    grid = pd.date_range(start.tz_convert("UTC"), end.tz_convert("UTC"), freq="h")
    schedule = pd.DatetimeIndex(funding_schedule)
    if schedule.tz is None or not schedule.is_unique or not schedule.isin(grid).all():
        raise ValueError("Funding schedule must contain unique times inside the chosen window")
    schedule = schedule.tz_convert("UTC").sort_values()
    market = pd.DataFrame({
        name: _read_series(paths, funding=False).reindex(grid)
        for name, paths in (("spot_open", spot), ("perp_open", perpetual), ("mark_open", mark))
    }, index=grid)
    if market.isna().any().any():
        raise ValueError("A price archive is missing one or more requested hours")
    rates = _read_series(funding, funding=True).loc[grid[0]:grid[-1]]
    if not rates.index.equals(schedule):
        raise ValueError("Funding archives do not match the supplied schedule")
    market["funding_rate"] = rates.reindex(grid, fill_value=0.0)
    market["is_funding"] = grid.isin(schedule)
    market.index.name = "timestamp"
    return market
