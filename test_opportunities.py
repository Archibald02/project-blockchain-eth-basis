"""Check the event ledger, causal forecasting and the held-out replay."""
import unittest

import numpy as np
import pandas as pd

from accounting import run_pair
from market import observations, per_hour
from opportunities import (
    MODELS, common_hyperliquid_window, decision_summary, entry_outcome, events,
    forecast_signals, hurdle_for_share, hyperliquid_history, market_history, walk_forward,
)
from strategy import CarryParams, INITIAL, SWITCH_COST


class OpportunityChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.market = market_history()
        cls.signals = forecast_signals(cls.market.funding)
        cls.labels = events(cls.market, cls.signals)

    def test_current_and_future_funding_cannot_change_forecasts(self):
        cutoff = pd.Timestamp("2026-09-04T01:00:00Z")
        mutated = self.market.funding.copy()
        mutated.loc[cutoff:] *= -27
        pd.testing.assert_frame_equal(forecast_signals(mutated).loc[:cutoff], self.signals.loc[:cutoff])

    def test_event_excess_reconciles_with_fractal(self):
        start = pd.Timestamp("2026-09-04T01:00:00Z")
        window = self.market.loc[start:start + pd.Timedelta(days=7)].assign(carry_14=0.0)
        isolated = entry_outcome(window)
        principal = INITIAL - SWITCH_COST
        params = CarryParams(mode="static", initial=principal)
        stats, _, _ = run_pair(window, observations(window, 14), params, verify_native=True)
        expected = stats["net_pnl"] - 2 * SWITCH_COST
        self.assertAlmostEqual(isolated["pair_pnl"], expected, places=7)
        aave = INITIAL * (np.prod(1 + per_hour(window.aave_apy.iloc[1:])) - 1)
        self.assertAlmostEqual(isolated["excess_pnl"], expected - aave, places=7)

    def test_entries_use_only_completed_labels(self):
        folds, perf = walk_forward(self.labels)
        self.assertTrue((folds.last_train_outcome < folds.fold_start).all())
        self.assertEqual(set(perf.forecast), {*MODELS, "selected"})

    def test_selection_is_not_affected_by_future_labels(self):
        before, _ = walk_forward(self.labels)
        cutoff = pd.Timestamp("2026-09-01T00:00:00Z")
        later = self.labels.copy()
        later.loc[later.exit >= cutoff, "excess_pnl"] *= -15
        modified, _ = walk_forward(later)
        pd.testing.assert_series_equal(before.loc[before.fold_start <= cutoff, "forecast"],
                                       modified.loc[modified.fold_start <= cutoff, "forecast"])

    def test_labels_use_intended_horizons_and_are_counted_once(self):
        self.assertTrue(((self.labels.exit - self.labels.entry).dt.days == self.labels.holding_days).all())
        counts = decision_summary(self.labels)
        for _, row in counts.iterrows():
            self.assertEqual(row.approved, row.approved_winners + row.false_entries)
            self.assertEqual(row.actual_winners, row.approved_winners + row.missed_winners)

    def test_risk_budget_lowers_hurdle_at_larger_spot_share(self):
        self.assertGreater(hurdle_for_share(.30), hurdle_for_share(.45))
        self.assertGreater(hurdle_for_share(.45), hurdle_for_share(.60))

    def test_venue_comparison_uses_completed_common_hours(self):
        shared = common_hyperliquid_window(hyperliquid_history(self.market))
        self.assertFalse(shared[["spot_open", "perp_open", "funding", "carry_14"]].isna().any().any())
        self.assertEqual(len(shared) % 24, 0)
        self.assertEqual(shared.index[0].hour, 0)
        self.assertEqual(shared.index[-1].hour, 23)


if __name__ == "__main__":
    unittest.main()
