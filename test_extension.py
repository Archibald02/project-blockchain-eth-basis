"""Checks for the frozen holdout, intrabar stress and transfer accounting."""
import unittest

import pandas as pd

from aave_index import compare
from accounting import run_pair
from backtest import OPPORTUNITY_RULE
from extension import EXTENSION, history, required_funding, risk_high
from market import HOURS_PER_YEAR, observations, read_json
from strategy import CarryParams
from transit import TransitCarryStrategy


class NewWindow(unittest.TestCase):
    def test_frozen_parameters_match_reference(self):
        protocol = read_json(EXTENSION / "protocol.json")
        rules = protocol["rules"]
        for key, field in [
            ("spot_share", "spot_share"), ("holding_cost_days", "expected_holding_days"),
            ("vol_limit", "vol_limit"), ("entry_buffer", "entry"),
            ("exit_spread", "exit_spread"), ("stop_leverage", "stop_leverage"),
        ]:
            self.assertEqual(rules[key], getattr(OPPORTUNITY_RULE, field))
        self.assertEqual(rules["initial_usdt"], OPPORTUNITY_RULE.initial)

    def test_both_assets_same_new_hours_and_no_missing_funding(self):
        protocol = read_json(EXTENSION / "protocol.json")
        manifest = read_json(EXTENSION / "market_manifest.json")
        start, end = pd.Timestamp(manifest["start"]), pd.Timestamp(manifest["end"])
        self.assertGreater(start, pd.Timestamp(protocol["prior_test_end_utc"]))
        self.assertEqual(start, pd.Timestamp(protocol["new_start_utc"]))
        self.assertLessEqual(end, pd.Timestamp(protocol["target_end_utc"]))
        for symbol in ("ETHUSDT", "BTCUSDT"):
            test = history(symbol, start, end)
            self.assertEqual(len(test), manifest["complete_days"] * 24)
            self.assertFalse(test.funding.isna().any())
            self.assertFalse(test.loc[test.index.hour % 8 != 0, "funding"].ne(0).any())

    def test_index_block_order_and_known_availability(self):
        payload = read_json(EXTENSION / "aave_index.json")
        self.assertEqual(payload["chain_id"], 8453)
        snapshots = payload["snapshots"]
        indexes = [int(x["normalized_income_ray"]) for x in snapshots]
        self.assertEqual(indexes, sorted(indexes))
        for row in snapshots:
            self.assertLessEqual(pd.Timestamp(row["block_timestamp"]),
                                 pd.Timestamp(row["requested_timestamp"]))
        value = compare({"normalized_income_ray": "1000"}, {"normalized_income_ray": "1100"})
        self.assertAlmostEqual(value, 9998 * 1.1 - 10002)

    def test_break_even_formula_at_reference_capital(self):
        expected = (.04 + (2 * .45 * .0017 + 2 * 4 / 10_000) * 365 / 30) / .45
        self.assertAlmostEqual(required_funding(10_000, .04, 30), expected)
        self.assertGreater(required_funding(1000, .04, 30), expected)
        self.assertLess(required_funding(10_000, .04, 90), expected)


class ExecutionSensitivity(unittest.TestCase):
    def setUp(self):
        index = pd.date_range("2026-12-01", periods=48, freq="h", tz="UTC")
        self.frame = pd.DataFrame({
            "spot_open": 100., "perp_open": 100., "mark_open": 100., "mark_high": 100.,
            "funding": 0., "aave_apy": .04, "carry_14": .5, "vol": .6,
        }, index=index)

    def simulate_transfer(self, params):
        frame = self.frame
        def factory():
            return TransitCarryStrategy(params, 6, frame.index[-1])
        return run_pair(frame, observations(frame, 14), params, strategy_factory=factory, extended=True)

    def test_active_transit_keeps_no_positions(self):
        stats, equity, _ = self.simulate_transfer(OPPORTUNITY_RULE)
        self.assertEqual(stats["trade_legs"], 4)
        self.assertTrue(equity.in_transit.iloc[:6].all())
        self.assertTrue(equity.in_transit.iloc[25:31].all())
        self.assertTrue(equity.lending.iloc[25:31].eq(0).all())
        self.assertTrue(equity.spot_eth.iloc[25:31].eq(0).all())
        self.assertGreater(equity.spot_eth.iloc[31], 0)

    def test_flat_transit_earns_no_deposit_yield_in_flight(self):
        stats, equity, _ = self.simulate_transfer(CarryParams(entry=.9))
        expected = 9996 * 1.04 ** ((47 - 12) / HOURS_PER_YEAR) - 10004
        self.assertAlmostEqual(stats["net_pnl"], expected, places=8)
        self.assertEqual(equity.in_transit.sum(), 12)

    def test_mark_high_can_cross_maintenance_without_hour_open_liquidation(self):
        frame = self.frame.copy()
        frame.loc[frame.index[2], "mark_high"] = 230
        params = CarryParams(mode="static", cost_multiple=0)
        stats, equity, _ = run_pair(frame, observations(frame, 14), params, extended=True)
        stress = risk_high(frame, equity)
        self.assertEqual(stats["liquidations"], 0)
        self.assertEqual(stress.breach.sum(), 1)
        self.assertTrue(stress.breach.iloc[2])


if __name__ == "__main__":
    unittest.main()
