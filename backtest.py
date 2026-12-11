"""Reproduce the research tables, execution ledger and robustness figures."""
import argparse
from dataclasses import dataclass, replace
from gzip import GzipFile
from itertools import product
import json
from pathlib import Path

import numpy as np
import pandas as pd

from accounting import run_lending, run_pair, with_initial
from market import DATA, FUNDING_WINDOWS, HOUR, funding_signal, load, observations, read_json
from strategy import CarryParams, INITIAL, PERP_FEE, SLIPPAGE, SPOT_FEE

OUT = Path(__file__).resolve().parent / "results"
TRAIN_START = pd.Timestamp("2025-12-22", tz="UTC")
SPLIT = pd.Timestamp("2026-07-01", tz="UTC")
ADAPTIVE, STATIC, REFERENCE, LENDING, OPPORTUNITY = (
    "Adaptive", "Static", "Fractal bands", "Aave V3 USDC", "Opportunity",
)
OPPORTUNITY_RULE = CarryParams(mode="opportunity", entry=0.0, exit_spread=0.015, vol_limit=0.95)
OPPORTUNITY_LOOKBACK = 14


def calibration(train):
    """Pick on training NAV alone; report the entire grid and fixed tie breaks."""
    max_vol = train.vol.quantile(0.80)
    rows = []
    for lookback in FUNDING_WINDOWS:
        history = observations(train, lookback)
        for entry, limit in product((0.0, 0.02, 0.04), (max_vol, float("inf"))):
            params = CarryParams(entry=entry, vol_limit=limit)
            stats, _, _ = run_pair(train, history, params)
            score = stats["total_return"] - stats["max_drawdown"]
            rows.append(dict(
                lookback=lookback, entry=entry, vol_limit=limit, score=score, **stats,
            ))
    grid = pd.DataFrame(rows).sort_values(
        ["score", "turnover", "lookback", "entry", "vol_limit"],
        ascending=[False, True, True, True, True],
    ).reset_index(drop=True)
    best = grid.iloc[0]
    return int(best.lookback), CarryParams(entry=best.entry, vol_limit=best.vol_limit), max_vol, grid


def bootstrap(daily: pd.Series, block: int, seed: int = 136):
    """Annualized paired daily-average spread under a moving-block resample."""
    n = len(daily)
    if not 1 <= block <= n:
        raise ValueError("Invalid bootstrap block size")
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n - block + 1, size=(5000, int(np.ceil(n / block))))
    samples = (starts[:, :, None] + np.arange(block)).reshape(5000, -1)[:, :n]
    distribution = daily.to_numpy()[samples].mean(axis=1) * 365
    return np.quantile(distribution, [0.025, 0.975]).tolist()


def primary_runs(test, lookback, params, output, verify_native):
    history = observations(test, lookback)
    v2_history = history if lookback == OPPORTUNITY_LOOKBACK else observations(test, OPPORTUNITY_LOOKBACK)
    plans = (
        (ADAPTIVE, params, history), (STATIC, CarryParams(mode="static"), history),
        (REFERENCE, None, history), (OPPORTUNITY, OPPORTUNITY_RULE, v2_history),
    )
    rows = []
    nav = {}
    for name, plan, items in plans:
        stats, equity, trades = run_pair(test, items, plan, name, verify_native=verify_native)
        slug = name.lower().replace(" ", "_")
        write_hourly(equity, output / f"{slug}_hourly.csv.gz")
        trades.to_csv(output / f"{slug}_trades.csv", index=False)
        rows.append(stats)
        nav[name] = with_initial(equity.nav)
    stats, values = run_lending(test)
    rows.append(stats)
    nav[LENDING] = with_initial(values)
    return pd.DataFrame(rows), pd.DataFrame(nav)


def cost_sensitivity(test, lookback, params):
    history = observations(test, lookback)
    rows = []
    for multiple in (0.0, 0.5, 1.0, 1.5, 2.0):
        for name, plan in ((ADAPTIVE, params), (STATIC, CarryParams(mode="static"))):
            stats, _, _ = run_pair(test, history, replace(plan, cost_multiple=multiple), name)
            rows.append(dict(cost_multiple=multiple, **stats))
    return pd.DataFrame(rows)


@dataclass(frozen=True)
class Scenario:
    name: str
    trading_cost: float = 1.0
    delay_hours: int = 0
    funding_factor: float = 1.0
    transfer_cost: float = 1.0
    principal: float = INITIAL
    aave_apy_change: float = 0.0


def scenarios(market, lookback, params):
    cases = (
        Scenario("Base"),
        Scenario("Trading costs ×2", trading_cost=2),
        Scenario("Transfer costs ×3", transfer_cost=3),
        Scenario("Execution +6 h", delay_hours=6),
        Scenario("Funding ×0.5", funding_factor=0.5),
        Scenario("Funding ×2", funding_factor=2),
        Scenario("Aave APY −2 pp", aave_apy_change=-0.02),
        Scenario("Principal 1,000", principal=1_000),
        Scenario("Principal 100,000", principal=100_000),
    )
    rows = []
    for case in cases:
        changed = market.copy()
        changed["funding"] *= case.funding_factor
        changed["aave_apy"] = (changed.aave_apy + case.aave_apy_change).clip(lower=0)
        for days in {lookback, OPPORTUNITY_LOOKBACK}:
            changed[f"carry_{days}"] = funding_signal(changed.funding, days)
        test = changed.loc[SPLIT:]
        adaptive_history = observations(test, lookback, case.delay_hours)
        opportunity_history = (
            adaptive_history if lookback == OPPORTUNITY_LOOKBACK
            else observations(test, OPPORTUNITY_LOOKBACK, case.delay_hours)
        )
        for name, plan, history in (
            (ADAPTIVE, params, adaptive_history),
            (OPPORTUNITY, OPPORTUNITY_RULE, opportunity_history),
            (STATIC, CarryParams(mode="static"), adaptive_history),
        ):
            policy = replace(plan, cost_multiple=case.trading_cost,
                             transfer_multiple=case.transfer_cost, initial=case.principal)
            stats, _, _ = run_pair(test, history, policy, name)
            delay = 0 if name == STATIC else case.delay_hours
            rows.append(dict(scenario=case.name, decision_delay_hours=delay, **stats))
        benchmark, _ = run_lending(test, initial=case.principal)
        rows.append(dict(scenario=case.name, decision_delay_hours=0, **benchmark))
    return pd.DataFrame(rows)


def chronological_folds(market):
    """Pre-test historical windows, each with a fresh expanding calibration."""
    rows = []
    for month in ("2026-04", "2026-05", "2026-06"):
        start = f"{month}-01"
        end = str((pd.Timestamp(start) + pd.offsets.MonthEnd()).date())
        boundary = pd.Timestamp(start, tz="UTC")
        train = market.loc[TRAIN_START:boundary - HOUR]
        window = market.loc[start:end]
        lookback, params, _, _ = calibration(train)
        history = observations(window, lookback)
        for name, plan in ((ADAPTIVE, params), (STATIC, CarryParams(mode="static"))):
            stats, _, _ = run_pair(window, history, plan, name)
            rows.append(dict(
                fold=start[:7], training_end=str(train.index[-1]),
                lookback=lookback, entry=params.entry, **stats,
            ))
        opportunity, _, _ = run_pair(
            window, observations(window, OPPORTUNITY_LOOKBACK), OPPORTUNITY_RULE, OPPORTUNITY,
        )
        lend, _ = run_lending(window)
        for stat in (opportunity, lend):
            rows.append(dict(fold=start[:7], training_end=str(train.index[-1]), **stat))
    return pd.DataFrame(rows)


def return_regimes(nav, test, max_vol):
    daily = nav.resample("D").last().pct_change().dropna()
    vol = test.vol.resample("D").first().reindex(daily.index)
    groups = {
        "High vol": daily.loc[vol > max_vol],
        "Normal vol": daily.loc[vol <= max_vol],
        "Jul–Aug": daily.loc[:"2026-08-31"],
        "Sep–Nov": daily.loc["2026-09-01":],
    }
    rows = [
        dict(regime=label, days=len(group), **((1 + group).prod() - 1).to_dict())
        for label, group in groups.items()
    ]
    return pd.DataFrame(rows), daily


def opportunity_diagnostics(test):
    decision = test.loc[test.index.hour == 1].copy()
    rule = OPPORTUNITY_RULE
    expected = rule.spot_share * decision[f"carry_{OPPORTUNITY_LOOKBACK}"]
    round_trip_share = 2 * rule.spot_share * (SPOT_FEE + PERP_FEE + 2 * SLIPPAGE)
    round_trip_share += 2 * rule.switch_cost / rule.initial
    hurdle = decision.aave_apy + round_trip_share * 365 / rule.expected_holding_days
    return pd.DataFrame({
        "funding_per_total_capital": expected, "aave_apy": decision.aave_apy,
        "entry_hurdle": hurdle, "vol": decision.vol,
        "entry_candidate_at_initial_equity": (expected >= hurdle) & (decision.vol <= rule.vol_limit),
    })


def write_hourly(table, path):
    # Leave out both gzip creation time and the original filename.
    with path.open("wb") as handle, GzipFile(fileobj=handle, filename="", mode="wb", mtime=0) as compressed:
        compressed.write(table.to_csv().encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--verify-native", action="store_true", help="Replay final strategies using Fractal.run")
    parser.add_argument("--no-plots", action="store_true")
    options = parser.parse_args()
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    market = load()
    train = market.loc[TRAIN_START:SPLIT - HOUR]
    test = market.loc[SPLIT:]
    features = ["vol", "aave_apy", *(f"carry_{days}" for days in FUNDING_WINDOWS)]
    if train.empty or test.empty or market.loc[TRAIN_START:, features].isna().any().any():
        raise ValueError("Calibration or test features are incomplete")

    lookback, params, max_vol, grid = calibration(train)
    metrics, nav = primary_runs(test, lookback, params, output, options.verify_native)
    sensitivity = cost_sensitivity(test, lookback, params)
    stress = scenarios(market, lookback, params)
    regimes, daily = return_regimes(nav, test, max_vol)
    folds = chronological_folds(market)
    decision = opportunity_diagnostics(test)
    cash_control, _, _ = run_pair(test, observations(test, lookback),
                                  replace(params, lend_idle=False), "Adaptive + cash")

    for name, table in {
        "calibration": grid, "test_metrics": metrics, "cost_sensitivity": sensitivity,
        "scenarios": stress, "regimes": regimes, "expanding_folds": folds,
        "cash_control": pd.DataFrame([cash_control]),
    }.items():
        table.to_csv(output / f"{name}.csv", index=False)
    decision.to_csv(output / "opportunity_daily.csv", index_label="timestamp")
    write_hourly(nav, output / "hourly_nav.csv.gz")

    spread = daily[ADAPTIVE] - daily[STATIC]
    intervals = {str(block): bootstrap(spread, block) for block in (3, 7, 14)}
    upstream = pd.read_csv(DATA / "reference/fractal_btc_nav.csv", parse_dates=["timestamp"])
    source = read_json(DATA / "market_manifest.json")
    summary = {
        "calibration_start": str(train.index[0]), "calibration_end": str(train.index[-1]),
        "test_start": str(test.index[0]), "test_end": str(test.index[-1]), "test_hours": len(test),
        "lookback_days": lookback, "entry_annual_carry": params.entry,
        "exit_annual_carry": params.entry - params.exit_spread,
        "vol_limit": float(params.vol_limit) if np.isfinite(params.vol_limit) else None,
        "calibration_vol_p80": max_vol, "test_funding_observations": int(test.funding_event.sum()),
        "test_funding_negative": int((test.funding < 0).sum()), "market_input_hours": source["hours"],
        "maximum_aave_snapshot_age_hours": float(test.aave_age_hours.max()),
        "test_underlying_spot_return": test.spot_open.iloc[-1] / test.spot_open.iloc[0] - 1,
        "test_aave_apy_mean": test.aave_apy.mean(),
        "max_reconciliation_error": float(metrics.max_reconciliation_error.max()),
        "opportunity_trade_days_passed": int(decision.entry_candidate_at_initial_equity.sum()),
        "opportunity_max_annual_funding_on_capital": float(decision.funding_per_total_capital.max()),
        "opportunity_min_annual_hurdle": float(decision.entry_hurdle.min()),
        "paired_active_minus_static_ci95_annualized": intervals["7"],
        "paired_bootstrap_intervals_annualized": intervals,
        "upstream_BTC_start": str(upstream.timestamp.iloc[0]),
        "upstream_BTC_end": str(upstream.timestamp.iloc[-1]),
        "upstream_BTC_pnl_vs_1m": upstream.net_balance.iloc[-1] - 1_000_000,
    }
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    if not options.no_plots:
        from charts import plot_equity, plot_robustness
        plot_equity(nav, output)
        plot_robustness(decision, sensitivity, output)
    print(metrics.set_index("strategy")[[
        "net_pnl", "annual_return", "sharpe", "max_drawdown", "peak_leverage", "trade_legs",
    ]].round(5).to_string())


if __name__ == "__main__":
    main()
