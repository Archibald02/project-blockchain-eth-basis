"""Load the frozen inputs and align funding, spot volatility and lending rates in UTC."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from fractal.core.base import Observation
from fractal.core.entities import SimpleLendingGlobalState

from strategy import PerpState, SpotState

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
HOURS_PER_YEAR = 365 * 24
FUNDING_WINDOWS = (3, 7, 14)
HOUR = pd.Timedelta(hours=1)
MARKET_COLUMNS = ["spot_open", "perp_open", "mark_open", "funding", "funding_event"]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def require_hourly(index: pd.DatetimeIndex, minimum: int = 2) -> None:
    if (
        len(index) < minimum
        or str(index.tz) != "UTC"
        or not index.equals(pd.date_range(index[0], periods=len(index), freq="h"))
        or index[0] != index[0].floor("h")
    ):
        raise ValueError("Expected a continuous hourly UTC index")


def volatility(prices, target: pd.DatetimeIndex) -> pd.Series:
    """Use the completed CoinGecko UTC days preceding the decision date."""
    raw = pd.DataFrame(prices, columns=["timestamp", "price"])
    raw.index = pd.to_datetime(raw.pop("timestamp"), unit="ms", utc=True)
    daily = raw.loc[raw.index == raw.index.normalize(), "price"].sort_index()
    if not daily.index.is_unique or not np.isfinite(daily).all() or (daily <= 0).any():
        raise ValueError("Invalid CoinGecko daily price observations")
    log_returns = np.log(daily.asfreq("D")).diff()
    estimates = log_returns.rolling(14).std() * np.sqrt(365)
    available_on = estimates.shift(freq="D")
    return available_on.reindex(target, method="ffill", tolerance=pd.Timedelta(hours=23))


def funding_signal(rates: pd.Series, days: int) -> pd.Series:
    """Annualize historical funding through t−1, before actions at t."""
    return rates.shift(1).rolling(days * 24).sum() * (365 / days)


def lending_rates(records, target: pd.DatetimeIndex) -> pd.DataFrame:
    raw = pd.DataFrame(records).dropna(subset=["apyBase"])
    raw["rate_timestamp"] = pd.to_datetime(raw.pop("timestamp"), utc=True)
    rates = raw[["rate_timestamp", "apyBase"]].sort_values("rate_timestamp")
    if not rates.rate_timestamp.is_unique or not np.isfinite(rates.apyBase).all():
        raise ValueError("Invalid Aave APY snapshots")
    aligned = pd.merge_asof(
        pd.DataFrame({"accrual_start": target - HOUR}),
        rates,
        left_on="accrual_start",
        right_on="rate_timestamp",
        direction="backward",
        tolerance=pd.Timedelta(days=3),
    )
    if aligned.apyBase.isna().any() or (aligned.apyBase <= -100).any():
        raise ValueError("Missing, stale or invalid Aave APY")
    return pd.DataFrame({
        "aave_apy": aligned.apyBase.to_numpy() / 100,
        "aave_age_hours": (aligned.accrual_start - aligned.rate_timestamp)
        .dt.total_seconds().to_numpy() / 3600,
    }, index=target)


def load(data_dir: Path = DATA) -> pd.DataFrame:
    market = pd.read_csv(data_dir / "market.csv.gz", index_col="timestamp", parse_dates=True)
    require_hourly(market.index)
    fields = market[MARKET_COLUMNS]
    if (
        not np.isfinite(fields.to_numpy()).all()
        or (fields.iloc[:, :3] <= 0).any().any()
        or not fields.funding_event.isin([0, 1]).all()
        or fields.loc[fields.funding_event == 0, "funding"].ne(0).any()
    ):
        raise ValueError("Invalid trade, mark or funding fields in the market archive")
    source = data_dir / "source"
    market["vol"] = volatility(read_json(source / "cg_ethereum.json")["prices"], market.index)
    for days in FUNDING_WINDOWS:
        market[f"carry_{days}"] = funding_signal(market.funding, days)
    lending = lending_rates(read_json(source / "aave_base_usdc_llama.json")["data"], market.index)
    return market.join(lending)


def per_hour(apy):
    """Convert an effective annual yield to an effective hourly yield."""
    return np.expm1(np.log1p(apy) / HOURS_PER_YEAR)


def lend_state(hourly_rate: float) -> SimpleLendingGlobalState:
    return SimpleLendingGlobalState(
        collateral_price=1.0, debt_price=1.0, lending_rate=hourly_rate, borrowing_rate=0.0,
    )


def observations(frame: pd.DataFrame, lookback: int, decision_delay: int = 0):
    """Move execution forward while keeping the original information cutoff."""
    require_hourly(frame.index)
    if not 0 <= decision_delay <= 22:
        raise ValueError("The execution delay must be between 0 and 22 hours")
    delayed_signal = frame[[f"carry_{lookback}", "vol", "aave_apy"]].shift(decision_delay)
    last = frame.index[-1]
    items = []
    for timestamp, values, signal, rate in zip(
        frame.index,
        frame[["spot_open", "perp_open", "mark_open", "funding"]].itertuples(index=False, name=None),
        delayed_signal.itertuples(index=False, name=None),
        per_hour(frame.aave_apy),
        strict=True,
    ):
        spot, trade_price, mark_price, funding = values
        carry, vol, signal_apy = signal
        items.append(Observation(timestamp=timestamp, states={
            "LENDING": lend_state(rate),
            "SPOT": SpotState(open=spot, close=spot, carry=carry, vol=vol,
                              aave_apy=signal_apy, review=timestamp.hour == 1 + decision_delay,
                              final=timestamp == last),
            "HEDGE": PerpState(mark_price=trade_price, funding_rate=funding,
                              exchange_mark=mark_price),
        }))
    return items
