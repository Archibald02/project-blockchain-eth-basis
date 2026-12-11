"""Synthetic fixtures for the offline Binance Vision proposal."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import pandas as pd

from upstream_proposal.binance_vision import load_binance_vision_hourly


class VisionChecks(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.start = pd.Timestamp("2026-01-01", tz="UTC")
        self.end = self.start + pd.Timedelta(hours=1)
        ms = int(self.start.timestamp()) * 1000
        self.spot = self.zip("spot", f"{ms * 1000},100\n{(ms + 3600000) * 1000},101\n")
        self.perp = self.zip("perp", f"open_time,open\n{ms},99\n{ms + 3600000},102\n")
        self.mark = self.zip("mark", f"open_time,open\n{ms},98\n{ms + 3600000},103\n")
        self.funding = self.zip("funding", f"calc_time,funding_interval_hours,last_funding_rate\n{ms + 7},8,-0.0001\n")

    def zip(self, name, text):
        path = Path(self.directory.name) / f"{name}.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr(f"{name}.csv", text)
        return path

    def load(self, **override):
        feeds = dict(spot=[self.spot], perpetual=[self.perp], mark=[self.mark], funding=[self.funding],
                     start=self.start, end=self.end, funding_schedule=pd.DatetimeIndex([self.start]))
        return load_binance_vision_hourly(**(feeds | override))

    def test_distinct_marks_trade_prices_and_funding(self):
        data = self.load()
        self.assertEqual(data.spot_open.tolist(), [100, 101])
        self.assertEqual(data.perp_open.tolist(), [99, 102])
        self.assertEqual(data.mark_open.tolist(), [98, 103])
        self.assertEqual(data.funding_rate.tolist(), [-.0001, 0])
        self.assertEqual(data.is_funding.tolist(), [True, False])

    def test_missing_funding_is_not_zero(self):
        with self.assertRaisesRegex(ValueError, "supplied schedule"):
            self.load(funding_schedule=pd.DatetimeIndex([self.start, self.end]))

    def test_missing_price_is_not_filled(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            self.load(end=self.end + pd.Timedelta(hours=1))

    def test_overlapping_files_raise(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.load(spot=[self.spot, self.spot])

    def test_non_hourly_bar_raises(self):
        off = int(self.start.timestamp()) * 1000 + 1
        malformed = self.zip("bad", f"{off},101\n")
        with self.assertRaisesRegex(ValueError, "hourly boundaries"):
            self.load(mark=[malformed])

    def test_naive_time_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.load(start=self.start.tz_localize(None))


if __name__ == "__main__":
    unittest.main()
