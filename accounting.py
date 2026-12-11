"""Run Fractal and reconcile its balance against an independent cash-flow ledger."""
from dataclasses import asdict

import numpy as np
import pandas as pd
from fractal.core.base import Observation

from market import HOURS_PER_YEAR, lend_state, per_hour, require_hourly
from strategy import (
    AaveBenchmark, CarryParams, CarryStrategy, INITIAL, LENDING_GAS, LendParams,
    PERP_FEE, SLIPPAGE, SPOT_FEE, SWITCH_COST, reference_strategy,
)

TRADE_COLUMNS = ["timestamp", "entity", "action", "traded_notional", "fee_paid"]


def with_initial(nav: pd.Series, initial: float = INITIAL) -> pd.Series:
    # Add the opening cash before the opening fee, exactly one second earlier.
    start = pd.Series([initial], index=[nav.index[0] - pd.Timedelta(seconds=1)])
    return pd.concat([start, nav])


def performance(nav: pd.Series, initial: float) -> dict:
    recorded = with_initial(nav, initial)
    daily = recorded.resample("D").last().pct_change().dropna()
    elapsed = (nav.index[-1] - nav.index[0]).total_seconds() / 3600
    deviation = daily.std()
    total = nav.iloc[-1] / initial - 1
    var95 = -float(daily.quantile(0.05)) if len(daily) else np.nan
    tail = daily[daily <= -var95]
    return {
        "net_pnl": nav.iloc[-1] - initial,
        "total_return": total,
        "annual_return": np.expm1(np.log1p(total) * HOURS_PER_YEAR / elapsed),
        "sharpe": daily.mean() / deviation * np.sqrt(365) if deviation > 1e-12 else np.nan,
        "max_drawdown": (1 - recorded / recorded.cummax()).max(),
        "var95_daily": var95,
        "expected_shortfall95_daily": -tail.mean() if len(tail) else np.nan,
    }


def record_pair(strategy, observations, *, extended=False):
    """Use Fractal.step directly and collect only the fields the study consumes."""
    spot = strategy.get_entity("SPOT")
    hedge = strategy.get_entity("HEDGE")
    lending = strategy.get_entity("LENDING")
    records = []
    margin_records = []
    for item in observations:
        strategy.step(item)
        records.append((
            spot.balance + hedge.balance + lending.balance,
            spot.internal_state.amount, hedge.size, lending.balance,
            hedge.mark_leverage, hedge.pre_trade_leverage,
            hedge.liquidation_adjustment, hedge.liquidated,
        ))
        if extended:
            margin_records.append((hedge.internal_state.collateral, hedge.internal_state.entry_price,
                                   bool(getattr(strategy, "in_transit", False))))
    states = pd.DataFrame(records, index=[item.timestamp for item in observations], columns=[
        "nav", "spot_eth", "perp_eth", "lending", "leverage_after",
        "leverage_before", "liquidation_adjustment", "liquidated",
    ])
    states.index.name = "timestamp"
    if extended:
        states[["perp_collateral", "perp_entry", "in_transit"]] = pd.DataFrame(
            margin_records, index=states.index,
        )
    trades = pd.DataFrame(
        [asdict(row) for row in strategy.execution_ledger.records], columns=TRADE_COLUMNS,
    )
    return states, trades


def run_pair(frame, observations, params: CarryParams | None = None,
             name="Adaptive", *, verify_native=False, strategy_factory=None, extended=False):
    initial = params.initial if params else INITIAL
    strategy = reference_strategy() if params is None else CarryStrategy(params=params)
    if strategy_factory is not None:
        if verify_native:
            raise ValueError("Native replay requires the standard registered strategy")
        strategy = strategy_factory()
    states, trades = record_pair(strategy, observations, extended=extended)
    if not states.index.equals(frame.index):
        raise ValueError("The simulation and market hours differ")

    # Accrual belongs to the position held over the interval, before actions at t.
    qty = states.spot_eth
    previous_qty = qty.shift(fill_value=0.0)
    previous_lend = states.lending.shift(fill_value=0.0)
    funding = previous_qty * frame.mark_open * frame.funding
    basis = previous_qty * (frame.spot_open - frame.perp_open).diff().fillna(0)
    interest = previous_lend * per_hour(frame.aave_apy)
    lending_in = (states.lending > 0) & (previous_lend == 0)
    lending_out = (states.lending == 0) & (previous_lend > 0)
    switches = lending_in | lending_out
    multiple = params.cost_multiple if params else 1.0
    switch_rate = params.switch_cost if params else SWITCH_COST
    transfer = (
        lending_in * switch_rate
        + lending_out * np.minimum(previous_lend + interest, switch_rate)
    )

    # Fractal collects one execution charge. Split it consistently for reporting.
    venue_fees = trades.entity.map({"SPOT": SPOT_FEE, "HEDGE": PERP_FEE})
    trades["commission"] = trades.traded_notional * venue_fees * multiple
    trades["slippage"] = trades.traded_notional * SLIPPAGE * multiple
    np.testing.assert_allclose(
        trades.fee_paid.to_numpy(dtype=float),
        (trades.commission + trades.slippage).to_numpy(dtype=float), rtol=0, atol=1e-9,
    )
    charges = trades.groupby("timestamp").fee_paid.sum().reindex(states.index, fill_value=0.0).astype(float)

    explained = funding + basis + interest - charges - transfer + states.liquidation_adjustment
    error = states.nav - (initial + explained.cumsum())
    np.testing.assert_allclose(error, 0, atol=1e-6, rtol=0, err_msg="Portfolio cash flow mismatch")
    np.testing.assert_allclose(qty, -states.perp_eth, atol=1e-8, rtol=0)
    np.testing.assert_allclose(states.iloc[-1][["spot_eth", "perp_eth", "lending"]].astype(float), 0,
                               atol=1e-8, rtol=0)
    if verify_native:
        audit_native(observations, params, states.nav, trades)

    equity = states.assign(
        funding=funding, basis_pnl=basis, interest=interest, execution_cost=charges,
        switch_cost=transfer, reconciliation_error=error,
    )
    stat = performance(equity.nav, initial)
    finite_leverage = equity[["leverage_before", "leverage_after"]].replace([np.inf, -np.inf], np.nan)
    stat.update(
        strategy=name, initial=initial, funding=funding.sum(), basis_pnl=basis.sum(),
        turnover=trades.traded_notional.sum() / initial,
        commissions=trades.commission.sum(), slippage=trades.slippage.sum(),
        gas=transfer.sum() * LENDING_GAS / SWITCH_COST,
        transfer_cost=transfer.sum() * (1 - LENDING_GAS / SWITCH_COST),
        interest=interest.sum(), lending_switches=int(switches.sum()), trade_legs=len(trades),
        exposure=float((previous_qty.iloc[1:] > 0).mean()),
        peak_leverage=float("inf") if np.isinf(equity.leverage_before).any() else finite_leverage.max().max(),
        liquidations=strategy.liquidations, margin_exits=strategy.margin_exits,
        liquidation_adjustment=equity.liquidation_adjustment.sum(),
        max_reconciliation_error=error.abs().max(),
    )
    return stat, equity, trades


def audit_native(observations, params, nav, ledger):
    strategy = reference_strategy() if params is None else CarryStrategy(params=params)
    native = strategy.run(observations)
    expected = native.to_dataframe().set_index("timestamp").net_balance
    np.testing.assert_allclose(expected, nav, atol=1e-8, rtol=0)
    expected_ledger = pd.DataFrame([asdict(row) for row in native.execution_records], columns=TRADE_COLUMNS)
    pd.testing.assert_frame_equal(ledger[TRADE_COLUMNS], expected_ledger)


def run_lending(frame, initial=INITIAL):
    require_hourly(frame.index)
    if initial <= 2 * LENDING_GAS:
        raise ValueError("Principal cannot cover deposit and withdrawal gas")
    strategy = AaveBenchmark(params=LendParams(principal=initial))
    lending = strategy.get_entity("LENDING")
    rates = per_hour(frame.aave_apy)
    balances = []
    for timestamp, rate in rates.items():
        strategy.step(Observation(timestamp=timestamp, states={"LENDING": lend_state(rate)}))
        balances.append(lending.balance)
    nav = pd.Series(balances, index=frame.index, name="nav")
    nav.iloc[-1] -= LENDING_GAS
    expected = (initial - LENDING_GAS) * np.prod(1 + rates.iloc[1:]) - LENDING_GAS
    np.testing.assert_allclose(nav.iloc[-1], expected, atol=1e-7, rtol=0)
    return dict(
        performance(nav, initial), strategy="Aave V3 USDC", initial=initial,
        gas=2 * LENDING_GAS, transfer_cost=0.0, commissions=0.0, slippage=0.0,
        turnover=0.0, trade_legs=0, funding=0.0, basis_pnl=0.0,
        interest=nav.iloc[-1] - initial + 2 * LENDING_GAS,
        max_reconciliation_error=abs(nav.iloc[-1] - expected),
    ), nav
