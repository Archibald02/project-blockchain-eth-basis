"""Run the study on frozen source data and write the whitepaper tables."""
from dataclasses import asdict, replace
from itertools import product
import json
from pathlib import Path

from fractal.core.base import Observation
from fractal.core.entities import SimpleLendingGlobalState, SimplePerpGlobalState
import matplotlib
matplotlib.use('Agg')
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from strategy import (
    AaveBenchmark, CarryParams, CarryStrategy, INITIAL, LENDING_GAS, PERP_FEE,
    SLIPPAGE, SPOT_FEE, SWITCH_COST, SpotState, reference_strategy,
)

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
OUT = ROOT / 'results'
HOURS = 365 * 24
SPLIT = '2026-07-01'
TRAIN_START = '2025-12-22'
NAMES = ['Adaptive', 'Static', 'Fractal bands', 'Aave V3 USDC']
COLORS = ['#005F73', '#BF5317', '#7264A4', '#32835C']


def load():
    market = pd.read_csv(DATA / 'market.csv.gz', index_col='timestamp', parse_dates=True)
    if not market.index.equals(pd.date_range(market.index[0], market.index[-1], freq='h')):
        raise ValueError('The market index must be contiguous and hourly')
    cg = pd.DataFrame(json.loads((DATA / 'source/cg_ethereum.json').read_text())['prices'],
                      columns=['timestamp', 'eth_usd'])
    cg.index = pd.to_datetime(cg.pop('timestamp'), unit='ms', utc=True)
    cg = cg.loc[cg.index == cg.index.normalize()].sort_index()
    if not cg.index.is_unique:
        raise ValueError('Duplicate CoinGecko daily observations')
    daily = cg['eth_usd'].asfreq('D')
    daily_vol = np.log(daily).diff().rolling(14).std() * np.sqrt(365)
    # A UTC observation on day d is allowed into decisions only on day d+1.
    market['vol'] = daily_vol.shift().reindex(market.index, method='ffill')
    for days in (3, 7, 14):
        market[f'carry_{days}'] = market.funding.shift().rolling(days * 24).sum() * 365 / days
    records = json.loads((DATA / 'source/aave_base_usdc_llama.json').read_text())['data']
    yields = pd.DataFrame(records)
    yields.index = pd.to_datetime(yields.pop('timestamp'), utc=True)
    apy = yields.apyBase.dropna().sort_index() / 100
    if not apy.index.is_unique:
        raise ValueError('Duplicate Aave rate observation')
    # Interest over (t-1h, t] uses the last rate known at t-1h.
    lagged = apy.reindex(market.index - pd.Timedelta(hours=1), method='ffill',
                         tolerance=pd.Timedelta(days=3))
    if lagged.isna().any():
        raise ValueError('Aave APY missing or more than 72 hours stale')
    market['aave_apy'] = lagged.to_numpy()
    return market


def observations(frame, lookback):
    last = frame.index[-1]
    return [
        Observation(timestamp=t, states={
            'LENDING': SimpleLendingGlobalState(
                collateral_price=1.0, debt_price=1.0,
                lending_rate=(1 + row.aave_apy) ** (1 / HOURS) - 1, borrowing_rate=0.0,
            ),
            'SPOT': SpotState(open=row.spot_open, close=row.spot_open, carry=carry,
                              vol=row.vol, review=t.hour == 1, final=t == last),
            'HEDGE': SimplePerpGlobalState(
                mark_price=row.perp_open,
                funding_rate=row.funding * row.mark_open / row.perp_open,
            ),
        })
        for (t, row), carry in zip(frame.iterrows(), frame[f'carry_{lookback}'], strict=True)
    ]


def metrics(nav):
    daily = nav.resample('D').last().pct_change().dropna()
    elapsed_hours = (nav.index[-1] - nav.index[0]).total_seconds() / 3600
    std = daily.std()
    return {
        'net_pnl': nav.iloc[-1] - INITIAL,
        'total_return': nav.iloc[-1] / INITIAL - 1,
        'annual_return': (nav.iloc[-1] / INITIAL) ** (HOURS / elapsed_hours) - 1,
        'sharpe': daily.mean() / std * np.sqrt(365) if std > 1e-12 else np.nan,
        'max_drawdown': (1 - nav / nav.cummax()).max(),
    }


def with_initial(nav):
    initial = pd.Series([INITIAL], index=[nav.index[0] - pd.Timedelta(seconds=1)])
    return pd.concat([initial, nav])


def run_pair(frame, obs, params=None, name='Adaptive'):
    strategy = reference_strategy() if params is None else CarryStrategy(params=params)
    result = strategy.run(obs)
    states = result.to_dataframe().set_index('timestamp')
    nav = states['net_balance']
    qty = states['SPOT_amount']
    assert abs(qty.iloc[-1]) < 1e-9 and abs(states.HEDGE_size.iloc[-1]) < 1e-9
    np.testing.assert_allclose(qty, -states.HEDGE_size, atol=1e-8)
    old_qty = qty.shift(fill_value=0.0)
    funding = old_qty * frame['mark_open'] * frame['funding']
    basis = old_qty * (frame['spot_open'] - frame['perp_open']).diff().fillna(0)
    ledger = pd.DataFrame([asdict(row) for row in result.execution_records],
                          columns=['timestamp', 'entity', 'action', 'traded_notional', 'fee_paid'])
    multiple = params.cost_multiple if params else 1.0
    commission_rate = {'SPOT': SPOT_FEE, 'HEDGE': PERP_FEE}
    ledger['commission'] = ledger['traded_notional'] * ledger['entity'].map(commission_rate) * multiple
    ledger['slippage'] = ledger['traded_notional'] * SLIPPAGE * multiple
    cost = ledger.groupby('timestamp')['fee_paid'].sum().reindex(nav.index, fill_value=0.0).astype(float)
    old_lending = states.LENDING_collateral.shift(fill_value=0.0)
    interest = old_lending * ((1 + frame.aave_apy) ** (1 / HOURS) - 1)
    switches = (states.LENDING_collateral > 0) != (old_lending > 0)
    switch_cost = switches * SWITCH_COST
    if not strategy.liquidations:
        np.testing.assert_allclose(
            nav, INITIAL + (funding + basis + interest - cost - switch_cost).cumsum(), rtol=0, atol=1e-6,
        )
    margin_ratio = abs(states.HEDGE_size) * frame.perp_open / states.HEDGE_balance.replace(0, np.nan)
    equity = pd.DataFrame({'nav': nav, 'spot_eth': qty, 'funding': funding,
                           'basis_pnl': basis, 'execution_cost': cost, 'perp_leverage': margin_ratio,
                           'lending': states.LENDING_collateral, 'interest': interest,
                           'switch_cost': switch_cost})
    stat = metrics(with_initial(nav))
    stat.update({
        'strategy': name, 'funding': funding.sum(), 'basis_pnl': basis.sum(),
        'turnover': ledger.traded_notional.sum() / INITIAL,
        'commissions': ledger.commission.sum(), 'slippage': ledger.slippage.sum(),
        'gas': switches.sum() * LENDING_GAS, 'transfer_cost': switches.sum() * (SWITCH_COST - LENDING_GAS),
        'interest': interest.sum(), 'lending_switches': int(switches.sum()),
        'trade_legs': len(ledger), 'exposure': (old_qty > 0).mean(),
        'peak_leverage': margin_ratio.max(), 'liquidations': strategy.liquidations,
        'margin_exits': strategy.margin_exits,
    })
    return stat, equity, ledger


def run_lending(frame):
    observations = [
        Observation(timestamp=t, states={'LENDING': SimpleLendingGlobalState(
            collateral_price=1.0, debt_price=1.0, lending_rate=(1 + rate) ** (1 / HOURS) - 1,
            borrowing_rate=0.0,
        )})
        for t, rate in frame.aave_apy.items()
    ]
    values = AaveBenchmark().run(observations).to_dataframe().set_index('timestamp').net_balance
    values.iloc[-1] -= LENDING_GAS
    assert np.isclose(values.iloc[-1], (INITIAL - LENDING_GAS) *
                      np.prod((1 + frame.aave_apy.iloc[1:]) ** (1 / HOURS)) - LENDING_GAS)
    return dict(metrics(with_initial(values)), strategy='Aave V3 USDC', gas=2 * LENDING_GAS,
                turnover=0.0, trade_legs=0, interest=values.iloc[-1] - INITIAL + 2 * LENDING_GAS), values


def calibrate(train):
    rows = []
    max_vol = train.vol.quantile(0.80)
    for lookback in (3, 7, 14):
        obs = observations(train, lookback)
        for entry, limit in product((0.0, 0.02, 0.04), (max_vol, float('inf'))):
            params = CarryParams(entry=entry, vol_limit=limit)
            stat, _, _ = run_pair(train, obs, params)
            score = stat['total_return'] - stat['max_drawdown']
            rows.append(dict(lookback=lookback, entry=entry, vol_limit=limit, score=score, **stat))
    candidates = pd.DataFrame(rows).sort_values(['score', 'turnover', 'lookback', 'entry'],
                                               ascending=[False, True, True, True])
    candidates.to_csv(OUT / 'calibration.csv', index=False)
    best = candidates.iloc[0]
    return int(best.lookback), CarryParams(entry=float(best.entry), vol_limit=float(best.vol_limit)), max_vol


def bootstrap(daily_returns):
    """Paired moving-block interval for the mean active-minus-static daily return."""
    n = len(daily_returns)
    rng = np.random.default_rng(136)
    starts = rng.integers(0, n - 7 + 1, size=(5000, int(np.ceil(n / 7))))
    blocks = (starts[:, :, None] + np.arange(7)).reshape(5000, -1)[:, :n]
    draws = daily_returns.to_numpy()[blocks].mean(axis=1) * 365
    return np.quantile(draws, [0.025, 0.975]).tolist()


def plot(nav, test, cases):
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.spines.top': False,
                         'axes.spines.right': False, 'axes.labelcolor': '#24364B'})
    fig, axes = plt.subplots(2, 1, figsize=(8.7, 5.2), sharex=True,
                             gridspec_kw={'height_ratios': [1.35, 1]})
    for name, color in zip(NAMES, COLORS, strict=True):
        axes[0].plot(nav.index, (nav[name] / INITIAL - 1) * 100, color=color, label=name, lw=1.5)
        axes[1].plot(nav.index, (nav[name] / nav[name].cummax() - 1) * 100, color=color, lw=1.3)
    axes[0].set_ylabel('Накопленный результат, %')
    axes[1].set_ylabel('Просадка, %')
    axes[0].legend(ncol=2, loc='upper left', frameon=False)
    for ax in axes:
        ax.grid(axis='y', alpha=.25)
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%d.%m'))
    fig.tight_layout()
    fig.savefig(OUT / 'equity.png', dpi=165)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(8.7, 2.9))
    x = test.funding.resample('W').sum() * 10_000
    axes[0].bar(x.index, x, width=5, color=np.where(x >= 0, '#32835C', '#BF5317'))
    axes[0].set_ylabel('Funding за неделю, б.п.')
    axes[0].xaxis.set_major_locator(mdates.MonthLocator())
    axes[0].xaxis.set_major_formatter(mdates.DateFormatter('%d.%m'))
    for label, color in zip(['Adaptive', 'Static'], COLORS[:2], strict=True):
        rows = cases[cases.strategy == label]
        axes[1].plot(rows.cost_multiple, rows.net_pnl, color=color, marker='o', label=label)
    axes[1].set_ylabel('Чистый PnL, USDT')
    axes[1].set_xlabel('Множитель торговых издержек')
    axes[1].legend(frameon=False)
    for ax in axes:
        ax.axhline(0, color='#667788', lw=.7)
        ax.grid(axis='y', alpha=.2)
    fig.tight_layout()
    fig.savefig(OUT / 'robustness.png', dpi=165)
    plt.close(fig)


def main():
    OUT.mkdir(exist_ok=True)
    market = load()
    train = market.loc[pd.Timestamp(TRAIN_START, tz='UTC'):pd.Timestamp(SPLIT, tz='UTC') - pd.Timedelta(hours=1)]
    test = market.loc[SPLIT:]
    assert train.index.max() < test.index.min()
    assert not train[['vol', 'carry_14']].isna().any().any()
    lookback, px, max_vol = calibrate(train)
    obs = observations(test, lookback)
    stats = []
    nav = pd.DataFrame()
    for name, p in zip(NAMES[:3], [px, CarryParams(mode='static'), None], strict=True):
        stat, equity, ledger = run_pair(test, obs, p, name)
        stats.append(stat)
        equity.to_csv(OUT / f'{name.lower().replace(" ", "_")}_hourly.csv.gz',
                      compression={'method': 'gzip', 'mtime': 0})
        ledger.to_csv(OUT / f'{name.lower().replace(" ", "_")}_trades.csv', index=False)
        nav[name] = with_initial(equity.nav)
    lending, lend_nav = run_lending(test)
    stats.append(lending)
    nav['Aave V3 USDC'] = with_initial(lend_nav)
    nav.to_csv(OUT / 'hourly_nav.csv.gz', compression={'method': 'gzip', 'mtime': 0})
    pd.DataFrame(stats).to_csv(OUT / 'test_metrics.csv', index=False)

    sensitivity = []
    for m, name in product((0, 0.5, 1, 1.5, 2), NAMES[:2]):
        p = px if name == 'Adaptive' else CarryParams(mode='static')
        stat, _, _ = run_pair(test, obs, replace(p, cost_multiple=m), name)
        sensitivity.append(dict(cost_multiple=m, **stat))
    no_lending = replace(px, lend_idle=False)
    cash_control, _, _ = run_pair(test, obs, no_lending, 'Adaptive + cash')
    pd.DataFrame([cash_control]).to_csv(OUT / 'cash_control.csv', index=False)
    cases = pd.DataFrame(sensitivity)
    cases.to_csv(OUT / 'cost_sensitivity.csv', index=False)

    daily_levels = nav.resample('D').last()
    daily = daily_levels.pct_change().dropna()
    spread = daily.Adaptive - daily.Static
    vol = test.vol.resample('D').first().reindex(daily.index)
    groups = [daily.loc[vol > max_vol], daily.loc[vol <= max_vol],
              daily.loc[:'2026-08-31'], daily.loc['2026-09-01':]]
    regimes = []
    for label, group in zip(['High vol', 'Normal vol', 'Jul–Aug', 'Sep–Nov'], groups, strict=True):
        regimes.append({'regime': label, 'days': len(group),
                        **((1 + group).prod() - 1).to_dict()})
    pd.DataFrame(regimes).to_csv(OUT / 'regimes.csv', index=False)
    upstream = pd.read_csv(DATA / 'reference/fractal_btc_nav.csv', parse_dates=['timestamp'])
    summary = {
        'calibration_start': str(train.index[0]), 'calibration_end': str(train.index[-1]),
        'test_start': str(test.index[0]), 'test_end': str(test.index[-1]),
        'lookback_days': lookback, 'entry_annual_carry': px.entry,
        'exit_annual_carry': px.entry - px.exit_spread,
        'vol_limit': None if np.isinf(px.vol_limit) else px.vol_limit,
        'calibration_vol_p80': max_vol, 'test_funding_observations': int(test.funding_event.sum()),
        'test_funding_negative': int((test.funding < 0).sum()),
        'test_underlying_spot_return': test.spot_open.iloc[-1] / test.spot_open.iloc[0] - 1,
        'test_aave_apy_mean': test.aave_apy.mean(),
        'paired_active_minus_static_ci95_annualized': bootstrap(spread),
        'upstream_BTC_start': str(upstream.timestamp.iloc[0]),
        'upstream_BTC_end': str(upstream.timestamp.iloc[-1]),
        'upstream_BTC_pnl_vs_1m': upstream.net_balance.iloc[-1] - 1_000_000,
    }
    (OUT / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    plot(nav, test, cases)
    print(pd.DataFrame(stats).set_index('strategy').round(5).to_string())


if __name__ == '__main__':
    main()
