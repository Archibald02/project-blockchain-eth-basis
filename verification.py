"""Targeted checks for the market feeds and Fractal cash-flow protocol."""
import json
import unittest

import numpy as np
import pandas as pd

from backtest import DATA, HOURS, load, observations, run_lending, run_pair
from strategy import CarryParams, INITIAL, SWITCH_COST


class HistoricalInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market = load()

    def test_archived_funding(self):
        manifest = json.loads((DATA / 'market_manifest.json').read_text())
        market = self.market
        self.assertEqual(len(market), manifest['hours'])
        self.assertEqual(market.funding_event.sum(), manifest['funding_events'])
        self.assertEqual(set(market.index[market.funding_event == 1].hour), {0, 8, 16})
        self.assertTrue((market.loc[market.funding_event == 0, 'funding'] == 0).all())
        self.assertTrue((market[['spot_open', 'perp_open', 'mark_open']] > 0).all().all())

    def test_features_are_causal(self):
        t = pd.Timestamp('2026-09-20 08:00', tz='UTC')
        expected_funding = self.market.loc[t - pd.Timedelta(days=14):t - pd.Timedelta(hours=1), 'funding']
        self.assertAlmostEqual(self.market.at[t, 'carry_14'], expected_funding.sum() * 365 / 14)
        self.assertAlmostEqual(self.market.at[t, 'vol'], self.market.at[t.normalize(), 'vol'])
        eth = json.loads((DATA / 'source/cg_ethereum.json').read_text())['prices']
        window = [price for ms, price in eth if t.normalize() - pd.Timedelta(days=15)
                  <= pd.Timestamp(ms, unit='ms', tz='UTC') < t.normalize()]
        self.assertEqual(len(window), 15)
        self.assertAlmostEqual(self.market.at[t, 'vol'], np.std(np.diff(np.log(window)), ddof=1) * np.sqrt(365))

    def test_lending_apy_aligns_to_accrual_start(self):
        t = pd.Timestamp('2026-11-15 23:00', tz='UTC')
        rows = json.loads((DATA / 'source/aave_base_usdc_llama.json').read_text())['data']
        known_rows = [row for row in rows if pd.Timestamp(row['timestamp']) <= t - pd.Timedelta(hours=1)]
        self.assertAlmostEqual(self.market.at[t, 'aave_apy'],
                               max(known_rows, key=lambda r: r['timestamp'])['apyBase'] / 100)


class PortfolioAccounting(unittest.TestCase):
    def setUp(self):
        dates = pd.date_range('2026-07-01', periods=25, freq='h', tz='UTC')
        self.frame = pd.DataFrame({'spot_open': 100., 'perp_open': 100., 'mark_open': 120.,
                                   'aave_apy': 0.04, 'carry_14': 0.10, 'vol': 0.6, 'funding': 0.},
                                  index=dates)
        # Neither strategy earns the first event. Static earns both later events.
        self.frame.iloc[0, self.frame.columns.get_loc('funding')] = 0.99
        self.frame.iloc[8, self.frame.columns.get_loc('funding')] = 0.002
        self.frame.iloc[16, self.frame.columns.get_loc('funding')] = -0.001

    def test_static_and_mark_notional(self):
        stat, equity, _ = run_pair(self.frame, observations(self.frame, 14),
                                   CarryParams(mode='static', cost_multiple=0), 'Static')
        self.assertAlmostEqual(stat['funding'], 45 * 120 * 0.001)
        self.assertEqual(stat['interest'], 0.0)
        self.assertEqual(stat['trade_legs'], 4)
        self.assertAlmostEqual(stat['net_pnl'], 5.4)
        self.assertAlmostEqual(equity.spot_eth.iloc[0], 45)
        self.assertEqual(equity.spot_eth.iloc[-1], 0.0)

    def test_flat_hybrid_switch_costs_and_interest(self):
        params = CarryParams(entry=0.2, cost_multiple=0)
        stat, _, _ = run_pair(self.frame, observations(self.frame, 14), params)
        expected = (INITIAL - SWITCH_COST) * (1.04 ** (24 / HOURS)) - SWITCH_COST - INITIAL
        self.assertAlmostEqual(stat['net_pnl'], expected, places=8)
        self.assertEqual(stat['trade_legs'], 0)
        self.assertEqual(stat['lending_switches'], 2)

    def test_active_hybrid_redeploys_after_exit(self):
        frame = pd.concat([self.frame.iloc[:-1]] * 3, ignore_index=True)
        frame.index = pd.date_range(self.frame.index[0], periods=len(frame), freq='h')
        frame.loc[frame.index[24:48], 'carry_14'] = -0.05
        stat, equity, _ = run_pair(frame, observations(frame, 14), CarryParams())
        self.assertLess(equity.spot_eth.iloc[25], 1e-9)
        self.assertGreater(equity.lending.iloc[25], 0)
        self.assertGreater(equity.spot_eth.iloc[49], 0)
        self.assertEqual(stat['lending_switches'], 4)
        self.assertEqual(stat['trade_legs'], 8)

    def test_lending_benchmark(self):
        stat, _ = run_lending(self.frame)
        self.assertAlmostEqual(stat['net_pnl'], 9998 * (1.04 ** (24 / HOURS)) - 10002)


if __name__ == '__main__':
    unittest.main()
