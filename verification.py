"""Numerical and causal regression checks for the study."""
from dataclasses import replace
import hashlib
import unittest

import numpy as np
import pandas as pd

from accounting import performance, run_lending, run_pair
from backtest import OPPORTUNITY_RULE, SPLIT, bootstrap, opportunity_diagnostics
from market import (
    DATA, HOURS_PER_YEAR, funding_signal, lending_rates, load, observations, read_json,
    require_hourly, volatility,
)
from strategy import CarryParams, INITIAL, SWITCH_COST


class DatasetChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market = load()

    def test_frozen_input_hashes(self):
        for line in (DATA / "SHA256SUMS").read_text().splitlines():
            expected, filename = line.split(maxsplit=1)
            self.assertEqual(hashlib.sha256((DATA / filename).read_bytes()).hexdigest(), expected)

    def test_funding_calendar_matches_snapshot(self):
        manifest = read_json(DATA / "market_manifest.json")
        self.assertEqual(len(self.market), manifest["hours"])
        self.assertEqual(self.market.funding_event.sum(), manifest["funding_events"])
        schedule = self.market.index[self.market.funding_event == 1]
        self.assertEqual(set(schedule.hour), {0, 8, 16})
        self.assertTrue((schedule[1:] - schedule[:-1] == pd.Timedelta(hours=8)).all())

    def test_funding_signal_ignores_current_and_future_prices(self):
        timestamp = pd.Timestamp("2026-09-20 08:00", tz="UTC")
        values = self.market.funding.copy()
        values.loc[timestamp:] = 0.99
        baseline = self.market.loc[:timestamp, "carry_14"]
        pd.testing.assert_series_equal(funding_signal(values, 14).loc[:timestamp], baseline,
                                       check_names=False)
        past = self.market.loc[timestamp - pd.Timedelta(days=14):
                               timestamp - pd.Timedelta(hours=1), "funding"]
        self.assertAlmostEqual(baseline.iloc[-1], past.sum() * 365 / 14)

    def test_volatility_ignores_target_day_price(self):
        timestamp = pd.Timestamp("2026-09-20 08:00", tz="UTC")
        prices = read_json(DATA / "source/cg_ethereum.json")["prices"]
        day = timestamp.normalize()
        past = [price for ms, price in prices if day - pd.Timedelta(days=15)
                <= pd.Timestamp(ms, unit="ms", tz="UTC") < day]
        self.assertEqual(len(past), 15)
        expected = np.std(np.diff(np.log(past)), ddof=1) * np.sqrt(365)
        self.assertAlmostEqual(self.market.at[timestamp, "vol"], expected)
        changed = [[ms, price if pd.Timestamp(ms, unit="ms", tz="UTC") < day else price * 10]
                   for ms, price in prices]
        actual = volatility(changed, pd.DatetimeIndex([timestamp])).iloc[0]
        self.assertAlmostEqual(actual, expected)

    def test_lending_uses_rate_known_at_interval_start(self):
        timestamp = pd.Timestamp("2026-11-15 23:00", tz="UTC")
        cutoff = timestamp - pd.Timedelta(hours=1)
        records = read_json(DATA / "source/aave_base_usdc_llama.json")["data"]
        latest = max(
            (row for row in records if pd.Timestamp(row["timestamp"]) <= cutoff),
            key=lambda row: row["timestamp"],
        )
        self.assertAlmostEqual(self.market.at[timestamp, "aave_apy"], latest["apyBase"] / 100)

    def test_stale_lending_rate_rejected(self):
        index = pd.DatetimeIndex([pd.Timestamp("2026-07-10", tz="UTC")])
        with self.assertRaisesRegex(ValueError, "stale"):
            lending_rates([{"timestamp": "2026-07-01T00:00:00Z", "apyBase": 4}], index)

    def test_hourly_index_validation(self):
        index = pd.date_range("2026-07-01", periods=3, freq="h", tz="UTC")
        for invalid in (index.delete(1), index.tz_localize(None), index[:1], index[::-1]):
            with self.subTest(index=invalid), self.assertRaises(ValueError):
                require_hourly(invalid)

    def test_delayed_execution_preserves_information_timestamp(self):
        frame = self.market.loc[SPLIT:].iloc[:48]
        normal = observations(frame, 14)
        delayed = observations(frame, 14, decision_delay=6)
        self.assertTrue(normal[1].states["SPOT"].review)
        self.assertFalse(delayed[1].states["SPOT"].review)
        self.assertTrue(delayed[7].states["SPOT"].review)
        for field in ("carry", "vol", "aave_apy"):
            self.assertEqual(getattr(normal[1].states["SPOT"], field),
                             getattr(delayed[7].states["SPOT"], field))
        self.assertEqual(delayed[7].states["HEDGE"].exchange_mark, frame.mark_open.iloc[7])

    def test_historical_hurdle_is_not_crossed(self):
        signals = opportunity_diagnostics(self.market.loc[SPLIT:])
        self.assertFalse(signals.entry_candidate_at_initial_equity.any())


class AccountingChecks(unittest.TestCase):
    def setUp(self):
        index = pd.date_range("2026-07-01", periods=25, freq="h", tz="UTC")
        self.frame = pd.DataFrame({
            "spot_open": 100., "perp_open": 100., "mark_open": 120.,
            "aave_apy": .04, "carry_14": .10, "vol": .6, "funding": 0.,
        }, index=index)
        self.frame.loc[index[[0, 8, 16]], "funding"] = [.99, .002, -.001]

    def run_policy(self, params, frame=None, verify_native=False):
        history = self.frame if frame is None else frame
        return run_pair(history, observations(history, 14), params, verify_native=verify_native)

    def test_static_funding_uses_exchange_mark_and_pretrade_position(self):
        stats, equity, _ = self.run_policy(CarryParams(mode="static", cost_multiple=0))
        self.assertAlmostEqual(stats["funding"], 45 * 120 * .001)
        self.assertEqual(stats["trade_legs"], 4)
        self.assertAlmostEqual(stats["net_pnl"], 5.4)
        self.assertAlmostEqual(equity.spot_eth.iloc[0], 45)
        self.assertEqual(equity.spot_eth.iloc[-1], 0.0)
        self.assertEqual(stats["exposure"], 1.0)

    def test_metrics_include_opening_fee_and_measure_actual_elapsed_time(self):
        index = pd.date_range("2026-08-01", periods=25, freq="h", tz="UTC")
        nav = pd.Series(np.linspace(9_900, 10_010, 25), index=index)
        stats = performance(nav, 10_000)
        self.assertAlmostEqual(stats["max_drawdown"], .01)
        self.assertAlmostEqual(stats["annual_return"], 1.001 ** 365 - 1)

    def test_fee_breakdown_matches_fractal_charges(self):
        stats, _, trades = self.run_policy(CarryParams(mode="static"))
        self.assertGreater(stats["commissions"], stats["slippage"])
        np.testing.assert_allclose(trades.commission + trades.slippage, trades.fee_paid)
        spot_entry = trades.iloc[0]
        self.assertAlmostEqual(spot_entry.commission, 4500 * .001)
        self.assertAlmostEqual(spot_entry.slippage, 4500 * .0001)

    def test_inactive_hybrid_reconciles_lending_interest_and_costs(self):
        stats, equity, _ = self.run_policy(CarryParams(entry=.2, cost_multiple=0))
        expected = (INITIAL - SWITCH_COST) * 1.04 ** (24 / HOURS_PER_YEAR) - SWITCH_COST - INITIAL
        self.assertAlmostEqual(stats["net_pnl"], expected, places=8)
        self.assertEqual(stats["lending_switches"], 2)
        self.assertEqual(equity.lending.iloc[-1], 0)

    def test_opportunity_stays_flat_when_alpha_is_below_its_hurdle(self):
        # At 10% funding, only 4.5% applies to the whole budget before trading costs.
        stats, _, _ = self.run_policy(OPPORTUNITY_RULE)
        self.assertEqual(stats["trade_legs"], 0)

    def test_opportunity_trades_when_hurdle_is_exceeded(self):
        high_funding = self.frame.assign(carry_14=.5)
        stats, equity, _ = self.run_policy(OPPORTUNITY_RULE, high_funding)
        self.assertEqual(stats["trade_legs"], 4)
        self.assertGreater(equity.spot_eth.iloc[1], 0)
        self.assertEqual(equity.lending.iloc[1], 0)

    def test_redeployment_after_exit(self):
        frame = pd.concat([self.frame.iloc[:-1]] * 3, ignore_index=True)
        frame.index = pd.date_range(self.frame.index[0], periods=len(frame), freq="h")
        frame.loc[frame.index[24:48], "carry_14"] = -.05
        stats, equity, _ = self.run_policy(CarryParams(), frame)
        self.assertEqual(equity.spot_eth.iloc[25], 0)
        self.assertGreater(equity.lending.iloc[25], 0)
        self.assertGreater(equity.spot_eth.iloc[49], 0)
        self.assertEqual(stats["lending_switches"], 4)

    def test_margin_peak_is_measured_before_forced_close(self):
        frame = self.frame.assign(mark_open=100.)
        frame.loc[frame.index[2], "mark_open"] = 200.
        stats, equity, _ = self.run_policy(CarryParams(lend_idle=False), frame)
        self.assertEqual(stats["margin_exits"], 1)
        self.assertGreaterEqual(equity.leverage_before.iloc[2], 4.0)
        self.assertEqual(equity.leverage_after.iloc[2], 0.0)

    def test_liquidation_uses_exchange_mark_and_reconciles(self):
        frame = self.frame.assign(mark_open=100., funding=0.)
        frame.loc[frame.index[3], "mark_open"] = 225.
        stats, equity, _ = self.run_policy(CarryParams(mode="static", cost_multiple=0), frame)
        self.assertEqual(stats["liquidations"], 1)
        self.assertEqual(equity.liquidation_adjustment.iloc[3], -5500)
        self.assertEqual(equity.spot_eth.iloc[3], 0)
        self.assertAlmostEqual(stats["net_pnl"], -5500)
        self.assertLess(stats["max_reconciliation_error"], 1e-8)

    def test_lending_closed_form(self):
        stats, _ = run_lending(self.frame)
        self.assertAlmostEqual(stats["net_pnl"], 9998 * 1.04 ** (24 / HOURS_PER_YEAR) - 10002)

    def test_native_fractal_run_agrees_with_fast_recording(self):
        for params in (CarryParams(), CarryParams(mode="static"), None, OPPORTUNITY_RULE):
            with self.subTest(params=params):
                self.run_policy(params, verify_native=True)

    def test_parameter_checks(self):
        for values in ({"spot_share": 1}, {"initial": 5}, {"cost_multiple": -1}, {"mode": "unknown"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(CarryParams(), **values)

    def test_bootstrap_reproducibility_and_constant_spread(self):
        constant = pd.Series([.001 / 365] * 20)
        np.testing.assert_allclose(bootstrap(constant, 7), [.001, .001], atol=1e-15)
        data = pd.Series(np.linspace(-.002, .002, 21))
        self.assertEqual(bootstrap(data, 3), bootstrap(data, 3))


if __name__ == "__main__":
    unittest.main()
