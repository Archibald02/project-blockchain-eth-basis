"""Frozen ETH holdout, BTC transfer, execution stress and opportunity map."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

import numpy as np
import pandas as pd

from aave_index import compare as compare_index
from accounting import run_lending, run_pair
from backtest import ADAPTIVE, LENDING, OPPORTUNITY, OPPORTUNITY_LOOKBACK, OPPORTUNITY_RULE, REFERENCE, STATIC, write_hourly
from market import DATA, funding_signal, observations, read_json, require_hourly
from strategy import CarryParams, INITIAL, LENDING_GAS, PERP_FEE, SLIPPAGE, SPOT_FEE, SWITCH_COST
from transit import TransitCarryStrategy

EXTENSION = DATA / "extension"
OUTPUT = Path(__file__).resolve().parent / "results/extension"
BASELINES = {
    ADAPTIVE: CarryParams(entry=.04, vol_limit=.7757378149382741),
    STATIC: CarryParams(mode="static"),
    REFERENCE: None,
    OPPORTUNITY: OPPORTUNITY_RULE,
}


def risk_high(frame, equity):
    """Stress the maintenance buffer of carried and newly opened shorts at the hourly mark high."""
    carried = -equity.perp_eth.shift(fill_value=0.0)
    carried_equity = (
        equity.perp_collateral.shift(fill_value=0.0)
        + carried * (equity.perp_entry.shift(fill_value=0.0) - frame.mark_high)
        + equity.funding.clip(upper=0.0)
    )
    post_size = -equity.perp_eth
    added = post_size > carried + 1e-10
    post_equity = equity.perp_collateral + post_size * (equity.perp_entry - frame.mark_high)
    carried_ratio = (carried_equity / (carried * frame.mark_high)).where(carried > 0)
    open_ratio = (post_equity / (post_size * frame.mark_high)).where(added)
    buffer = pd.concat([carried_ratio, open_ratio], axis=1).min(axis=1)
    return pd.DataFrame({
        "mark_high": frame.mark_high, "stress_margin_ratio": buffer,
        "stress_buffer": buffer - .05, "breach": buffer.le(.05),
    })


def required_funding(principal, aave, holding_days):
    """Approximate annual funding rate on the perp notional, not on total equity."""
    share = OPPORTUNITY_RULE.spot_share
    trade_fraction = 2 * share * (SPOT_FEE + PERP_FEE + 2 * SLIPPAGE)
    fixed_fraction = 2 * SWITCH_COST / principal
    return (aave + (trade_fraction + fixed_fraction) * 365 / holding_days) / share


def break_even():
    capital = (1_000, 3_000, 10_000, 30_000, 100_000)
    apys = (0.0, 0.02, 0.04, 0.06, 0.08)
    horizons = (7, 14, 30, 60, 90)
    return pd.DataFrame([
        {"capital_usdt": principal, "aave_apy": apy, "holding_days": days,
         "required_annual_funding": required_funding(principal, apy, days)}
        for principal in capital for apy in apys for days in horizons
    ])


def history(symbol, start, end):
    frame = pd.read_csv(EXTENSION / f"{symbol.lower()}.csv.gz", index_col="timestamp", parse_dates=True)
    require_hourly(frame.index)
    if frame.index[0] != start - pd.Timedelta(days=OPPORTUNITY_LOOKBACK) or frame.index[-1] != end:
        raise ValueError("Frozen input does not cover the expected warm-up and test boundaries")
    frame["carry_14"] = funding_signal(frame.funding, OPPORTUNITY_LOOKBACK)
    test = frame.loc[start:end]
    if test.isna().any().any() or (test.mark_high < test.mark_open).any():
        raise ValueError("Invalid extension observations")
    return test


def known_apy_signal(test):
    decision = test.loc[test.index.hour == 1].copy()
    return pd.DataFrame({
        "forecast_perp_funding": decision.carry_14,
        "funding_entry_floor": required_funding(INITIAL, decision.aave_apy, 30),
        "vol": decision.vol,
    })


def process_market(symbol, start, end, output):
    test = history(symbol, start, end)
    events = observations(test, OPPORTUNITY_LOOKBACK)
    metrics = []
    stresses = []
    for name, params in BASELINES.items():
        stat, equity, trades = run_pair(test, events, params, name, verify_native=True, extended=True)
        metrics.append(dict(symbol=symbol, **stat))
        drawdown = risk_high(test, equity)
        low = drawdown.stress_margin_ratio.min()
        stresses.append(dict(symbol=symbol, strategy=name, held_hours=int(drawdown.stress_margin_ratio.count()),
                             minimum_margin_ratio=low, breached_hours=int(drawdown.breach.sum())))
        if name == OPPORTUNITY:
            write_hourly(equity, output / f"{symbol.lower()}_v2_equity.csv.gz")
        if name == STATIC:
            write_hourly(drawdown, output / f"{symbol.lower()}_static_mark_stress.csv.gz")
        trades.to_csv(output / f"{symbol.lower()}_{name.lower().replace(' ', '_')}_trades.csv", index=False)
    passive, _ = run_lending(test)
    metrics.append(dict(symbol=symbol, **passive))

    transfer_checks = []
    for name in (ADAPTIVE, OPPORTUNITY):
        policy = BASELINES[name]
        sim = lambda policy=policy: TransitCarryStrategy(policy, 6, end)
        stat, equity, _ = run_pair(test, events, policy, name, strategy_factory=sim, extended=True)
        if ((equity.spot_eth != 0) | (equity.lending != 0))[equity.in_transit].any():
            raise AssertionError("Capital in transit is also placed elsewhere")
        transfer_checks.append(dict(symbol=symbol, transit_hours=int(equity.in_transit.sum()), **stat))

    signal = known_apy_signal(test)
    signal.to_csv(output / f"{symbol.lower()}_hurdle_daily.csv", index_label="timestamp")
    v2 = next(row for row in metrics if row["strategy"] == OPPORTUNITY)
    out = {
        "days": len(test) // 24, "hours": len(test), "funding_events": int((test.index.hour % 8 == 0).sum()),
        "v2_trade_legs": v2["trade_legs"],
        "v2_vs_aave_pnl": v2["net_pnl"] - passive["net_pnl"],
        "eligible_entries_at_initial_equity": int((
            (signal.forecast_perp_funding >= signal.funding_entry_floor)
            & (signal.vol <= OPPORTUNITY_RULE.vol_limit)
        ).sum()),
        "minimum_forecast_shortfall": float((signal.funding_entry_floor - signal.forecast_perp_funding).min()),
        "passive_aave_model_pnl": passive["net_pnl"],
    }
    return metrics, stresses, transfer_checks, out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = read_json(EXTENSION / "market_manifest.json")
    protocol = read_json(EXTENSION / "protocol.json")
    start, end = pd.Timestamp(manifest["start"]), pd.Timestamp(manifest["end"])
    if start != pd.Timestamp(protocol["new_start_utc"]) or end > pd.Timestamp(protocol["target_end_utc"]):
        raise ValueError("The benchmark window differs from the frozen protocol")
    if start <= pd.Timestamp(protocol["prior_test_end_utc"]):
        raise ValueError("The new test overlaps the previous test")
    index_data = read_json(EXTENSION / "aave_index.json")["snapshots"]
    if pd.Timestamp(index_data[0]["requested_timestamp"]) != start or pd.Timestamp(
        index_data[-1]["requested_timestamp"]
    ) != end:
        raise ValueError("Aave index window must match the trading test")
    metrics, stresses, transfers, detail = [], [], [], {}
    for symbol in ("ETHUSDT", "BTCUSDT"):
        rows, mark_stress, delay_rows, summary = process_market(symbol, start, end, args.output)
        metrics.extend(rows)
        stresses.extend(mark_stress)
        transfers.extend(delay_rows)
        detail[symbol] = summary
    tables = {
        "holdout_metrics": pd.DataFrame(metrics), "intrabar_margin": pd.DataFrame(stresses),
        "transfer_delay": pd.DataFrame(transfers), "break_even": break_even(),
    }
    for name, table in tables.items():
        table.to_csv(args.output / f"{name}.csv", index=False)
    index_pnl = compare_index(index_data[0], index_data[-1], gas_each=LENDING_GAS)
    payload = {
        "start": str(start), "end": str(end), "frozen_v2": asdict(OPPORTUNITY_RULE),
        "aave_onchain_pnl": index_pnl, "aave_snapshots": len(index_data),
        "aave_onchain_minus_model": index_pnl - detail["ETHUSDT"]["passive_aave_model_pnl"],
        "markets": detail,
    }
    (args.output / "summary.json").write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n")
    print(tables["holdout_metrics"][["symbol", "strategy", "net_pnl", "trade_legs"]].to_string(index=False))


if __name__ == "__main__":
    main()
