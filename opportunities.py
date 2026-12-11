"""Measure missed basis entries, compare causal funding forecasts and replay venues."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pandas as pd

from accounting import run_lending, run_pair
from backtest import ADAPTIVE, OPPORTUNITY, OPPORTUNITY_RULE, SPLIT, STATIC, write_hourly
from extension import BASELINES, required_funding
from market import DATA, funding_signal, load, observations, per_hour, require_hourly
from strategy import INITIAL, PERP_FEE, SLIPPAGE, SPOT_FEE, SWITCH_COST

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "results/opportunities"
HORIZONS = (7, 14, 30)
SHARES = (.30, .45, .60)
MODELS = ("mean14", "ewma7", "conservative14")
START_LABELS = pd.Timestamp("2026-01-01", tz="UTC")


def market_history():
    original = load().drop(columns=["funding_event"])
    extension = pd.read_csv(DATA / "extension/ethusdt.csv.gz",
                            index_col="timestamp", parse_dates=True)
    newer = extension.loc[extension.index > original.index[-1]]
    columns = ["spot_open", "perp_open", "mark_open", "funding", "aave_apy", "vol"]
    combined = pd.concat([original[columns], newer[columns]])
    require_hourly(combined.index)
    return combined


def forecast_signals(funding):
    """Each index entry uses settlements at earlier hours only."""
    settled = funding.shift(1)
    baseline = funding_signal(funding, 14)
    weighted = settled.ewm(halflife=7 * 24, min_periods=14 * 24, adjust=True).mean() * (365 * 24)
    daily = settled.rolling(24).sum()
    complete = pd.concat([daily.shift(24 * lag) for lag in range(14)], axis=1)
    error = complete.std(axis=1, skipna=False, ddof=1) * 365 / np.sqrt(14)
    return pd.DataFrame({"mean14": baseline, "ewma7": weighted, "conservative14": baseline - error})


def entry_outcome(window, share=.45):
    """Exact isolated cash flows for opening from Aave and returning to Aave."""
    spot, futures, mark, rate, apy = (
        window[key].to_numpy() for key in ("spot_open", "perp_open", "mark_open", "funding", "aave_apy")
    )
    principal = INITIAL - SWITCH_COST
    spot_cost = SPOT_FEE + SLIPPAGE
    perp_cost = PERP_FEE + SLIPPAGE
    q = share * principal * (1 - spot_cost) / spot[0]
    margin = (1 - share) * principal - q * futures[0] * perp_cost
    funding = np.r_[0, np.cumsum(q * mark[1:] * rate[1:])]
    marked_equity = margin + funding + q * (futures[0] - mark)
    breach = np.flatnonzero(marked_equity[1:] <= .05 * q * mark[1:]) + 1
    liquidated = bool(breach.size)
    exit_idx = int(breach[0]) if liquidated else len(window) - 1
    after = 0.0 if liquidated else (
        margin + funding[exit_idx] + q * (futures[0] - futures[exit_idx])
        - q * futures[exit_idx] * perp_cost
    )
    net = spot[exit_idx] * q * (1 - spot_cost) + after - SWITCH_COST
    lending = np.cumprod(1 + per_hour(apy[1:]))
    # After a liquidation, reinvest any recovered spot cash until the planned endpoint.
    if liquidated and exit_idx < len(window) - 1:
        net *= lending[-1] / lending[exit_idx - 1]
    aave = INITIAL * lending[-1]
    return {
        "pair_pnl": net - INITIAL, "aave_pnl": aave - INITIAL,
        "excess_pnl": net - aave, "liquidated": liquidated,
        "funding": funding[exit_idx],
    }


def events(market, signals):
    stamps = market.index[(market.index >= START_LABELS) & (market.index.hour == 1)]
    inputs = market.join(signals)
    outcomes = []
    for t in stamps:
        row = inputs.loc[t]
        if row[[*MODELS, "vol", "aave_apy"]].isna().any():
            continue
        for days in HORIZONS:
            end = t + pd.Timedelta(days=days)
            if end > market.index[-1]:
                continue
            hurdle = required_funding(INITIAL, row.aave_apy, days)
            window = market.loc[t:end]
            outcomes.append({
                "entry": t, "exit": end, "holding_days": days, "entry_hurdle": hurdle,
                "volatility": row.vol,
                "realized_annual_funding": window.funding.iloc[1:].sum() * 365 / days,
                **{model: row[model] for model in MODELS},
                **entry_outcome(window),
            })
    table = pd.DataFrame(outcomes)
    for model in MODELS:
        table[f"enter_{model}"] = (table[model] >= table.entry_hurdle) & (
            table.volatility <= OPPORTUNITY_RULE.vol_limit
        )
    return table


def decision_summary(labels, start=SPLIT):
    test = labels.loc[labels.entry >= start]
    rows = []
    for days, group in test.groupby("holding_days"):
        for model in MODELS:
            approved = group[f"enter_{model}"]
            profitable = group.excess_pnl.gt(0)
            forecast_error = group[model] - group.realized_annual_funding
            rows.append({
                "holding_days": days, "forecast": model, "candidates": len(group),
                "actual_winners": int(profitable.sum()),
                "approved": int(approved.sum()), "approved_winners": int((approved & profitable).sum()),
                "missed_winners": int((~approved & profitable).sum()),
                "false_entries": int((approved & ~profitable).sum()),
                "average_approved_excess_pnl": group.loc[approved, "excess_pnl"].mean(),
                "max_excess_pnl_all_candidates": group.excess_pnl.max(),
                "mae_annual_funding": forecast_error.abs().mean(),
                "rmse_annual_funding": np.sqrt(forecast_error.pow(2).mean()),
                "mean_forecast_bias": forecast_error.mean(),
            })
    return pd.DataFrame(rows)


def nonoverlapping(events, model):
    """Choose the first signaled trades chronologically with no overlapping positions."""
    selected = []
    available = None
    for row in events.sort_values("entry").itertuples(index=False):
        if getattr(row, f"enter_{model}") and (available is None or row.entry >= available):
            selected.append(row)
            available = row.exit
    return selected


def walk_forward(labels, horizon=30):
    """Refit the choice of forecast at each monthly boundary using matured results."""
    table = labels.loc[labels.holding_days == horizon]
    months = pd.date_range(SPLIT, labels.entry.max(), freq="MS")
    folds = []
    allocations = []
    for boundary in months:
        end = boundary + pd.offsets.MonthBegin()
        known = table.loc[table.exit < boundary]
        eligible = table.loc[table.entry.ge(boundary) & table.entry.lt(end)]
        if eligible.empty:
            continue
        returns = {
            model: sum(t.excess_pnl for t in nonoverlapping(known, model)) for model in MODELS
        }
        errors = {model: (known[model] - known.realized_annual_funding).abs().mean() for model in MODELS}
        best = max(MODELS, key=lambda model: (returns[model], -errors[model])) if not known.empty else MODELS[0]
        folds.append({
            "fold_start": boundary, "train_matured_events": len(known),
            "last_train_outcome": known.exit.max(), "forecast": best,
            **{f"training_excess_{model}": value for model, value in returns.items()},
            "test_candidates": len(eligible), "test_approved": int(eligible[f"enter_{best}"].sum()),
        })
        eligible = eligible.copy()
        eligible["enter_selected"] = eligible[f"enter_{best}"]
        allocations.append(eligible)
    combined = pd.concat(allocations, ignore_index=True)
    games = []
    for model in (*MODELS, "selected"):
        trades = nonoverlapping(combined, model)
        games.append({
            "forecast": model, "holding_days": horizon,
            "nonoverlapping_trades": len(trades),
            "positive_trades": sum(t.excess_pnl > 0 for t in trades),
            "sum_excess_at_constant_principal": sum(t.excess_pnl for t in trades),
        })
    return pd.DataFrame(folds), pd.DataFrame(games)


def capital_allocations(market):
    test = market.loc[SPLIT:]
    obs = observations(test, 14)
    rows = []
    for share in SHARES:
        for name in (STATIC, ADAPTIVE, OPPORTUNITY):
            policy = replace(BASELINES[name], spot_share=share)
            row, _, _ = run_pair(test, obs, policy, name=name, verify_native=True)
            rows.append({"spot_share": share, "initial_margin_share": 1-share,
                         "funding_hurdle_at_4pct": hurdle_for_share(share), **row})
    return pd.DataFrame(rows)


def hurdle_for_share(share):
    costs = 2 * share * (SPOT_FEE + PERP_FEE + 2 * SLIPPAGE) + 2 * SWITCH_COST / INITIAL
    return (.04 + costs * 365 / 30) / share


def hyperliquid_history(market):
    raw = pd.read_csv(DATA / "opportunities/hyperliquid_eth.csv.gz",
                      index_col="timestamp", parse_dates=True)
    fresh = raw.join(market[["vol", "aave_apy"]], how="inner")
    fresh["carry_14"] = funding_signal(fresh.funding, 14)
    return fresh


def common_hyperliquid_window(fresh):
    bins = fresh.index.normalize()
    valid = fresh.notna().all(axis=1).groupby(bins).sum()
    days = valid.loc[SPLIT:].eq(24)
    group = (~days).cumsum()
    valid_blocks = days.loc[days].groupby(group[days])
    block = max((part for _, part in valid_blocks), key=len, default=None)
    if block is None:
        raise ValueError("No fully covered common period")
    return fresh.loc[block.index[0]:block.index[-1] + pd.Timedelta(hours=23)]


def venue_comparison(market, hyperliquid):
    binance = market.loc[hyperliquid.index]
    rows = []
    for venue, data in (("Binance", binance), ("Hyperliquid", hyperliquid)):
        # Both venues use their perp trade price as a matched proxy; Binance native
        # mark is included separately to quantify the approximation on one side.
        modes = ("trade proxy", "native Binance mark") if venue == "Binance" else ("trade proxy",)
        for convention in modes:
            feed = data.copy()
            if convention == "trade proxy":
                feed["mark_open"] = feed.perp_open
            obs = observations(feed, 14)
            for name in (STATIC, ADAPTIVE, OPPORTUNITY):
                stat, _, _ = run_pair(feed, obs, BASELINES[name], name=name, verify_native=True)
                rows.append(dict(venue=venue, risk_and_funding_price=convention, **stat))
            passive, _ = run_lending(feed)
            rows.append(dict(venue=venue, risk_and_funding_price=convention, **passive))
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    market = market_history()
    signals = forecast_signals(market.funding)
    market["carry_14"] = signals.mean14
    labels = events(market, signals)
    folds, forecasts = walk_forward(labels)
    hyperliquid = hyperliquid_history(market)
    coverage = common_hyperliquid_window(hyperliquid)
    venues = venue_comparison(market, coverage)
    mark_proxy = hyperliquid.assign(mark_open=hyperliquid.perp_open)
    hl_labels = events(mark_proxy, forecast_signals(mark_proxy.funding))
    hl_folds, hl_forecasts = walk_forward(hl_labels)
    tables = {
        "entry_events": labels, "signal_quality": decision_summary(labels),
        "forecast_folds": folds, "forecast_portfolio": forecasts,
        "capital_allocation": capital_allocations(market), "venue_comparison": venues,
        "hyperliquid_entry_events": hl_labels, "hyperliquid_signal_quality": decision_summary(hl_labels),
        "hyperliquid_forecast_folds": hl_folds, "hyperliquid_forecast_portfolio": hl_forecasts,
    }
    for name, table in tables.items():
        if name.endswith("entry_events"):
            write_hourly(table, output / f"{name}.csv.gz")
        else:
            table.to_csv(output / f"{name}.csv", index=False)
    summary = {
        "evaluation_start": str(SPLIT), "market_end": str(market.index[-1]),
        "event_labels_overlap": True, "primary_decision_holding_days": 30,
        "venue_start": str(coverage.index[0]), "venue_end": str(coverage.index[-1]),
        "venue_hours": len(coverage), "hyperliquid_funding_frequency": "hourly",
        "risk_price_proxy": "perp trade open on both venues; Binance native mark reported separately",
        "common_fees": {"spot": SPOT_FEE, "perpetual": PERP_FEE, "slippage_each_leg": SLIPPAGE},
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(tables["signal_quality"].to_string(index=False))
    print(tables["hyperliquid_signal_quality"].to_string(index=False))
    print(venues[["venue", "risk_and_funding_price", "strategy", "net_pnl", "trade_legs"]].to_string(index=False))


if __name__ == "__main__":
    main()
