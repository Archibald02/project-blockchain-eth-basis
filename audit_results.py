"""Compare a clean replay with the figures distributed in the repository."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from market import read_json

TABLES = (
    "adaptive_hourly.csv.gz", "adaptive_trades.csv", "calibration.csv", "cash_control.csv",
    "cost_sensitivity.csv", "expanding_folds.csv", "fractal_bands_hourly.csv.gz",
    "fractal_bands_trades.csv", "hourly_nav.csv.gz", "opportunity_daily.csv",
    "opportunity_hourly.csv.gz", "opportunity_trades.csv", "regimes.csv", "scenarios.csv",
    "static_hourly.csv.gz", "static_trades.csv", "test_metrics.csv",
)


def compare_value(expected, actual, path):
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            raise ValueError(f"Keys changed at {path}")
        for key, value in expected.items():
            compare_value(value, actual[key], f"{path}.{key}")
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            raise ValueError(f"List length changed at {path}")
        for index, (left, right) in enumerate(zip(expected, actual, strict=True)):
            compare_value(left, right, f"{path}[{index}]")
    elif isinstance(expected, float):
        np.testing.assert_allclose(actual, expected, rtol=1e-7, atol=1e-8, err_msg=path)
    elif expected != actual:
        raise ValueError(f"Value changed at {path}: {expected!r} != {actual!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", type=Path)
    parser.add_argument("replayed", type=Path)
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--opportunities", action="store_true")
    args = parser.parse_args()
    for name in TABLES:
        expected = pd.read_csv(args.expected / name)
        replayed = pd.read_csv(args.replayed / name)
        pd.testing.assert_frame_equal(expected, replayed, check_exact=False, rtol=1e-7, atol=1e-8,
                                      obj=name)
    compare_value(read_json(args.expected / "summary.json"),
                  read_json(args.replayed / "summary.json"), "summary")
    if args.extended:
        expected_dir = args.expected / "extension"
        replay_dir = args.replayed / "extension"
        paths = sorted(path.name for path in expected_dir.iterdir()
                       if path.name.endswith((".csv", ".csv.gz")))
        for name in paths:
            expected = pd.read_csv(expected_dir / name)
            replayed = pd.read_csv(replay_dir / name)
            pd.testing.assert_frame_equal(expected, replayed, check_exact=False,
                                          rtol=1e-7, atol=1e-8, obj=name)
        compare_value(read_json(expected_dir / "summary.json"),
                      read_json(replay_dir / "summary.json"), "extension.summary")
        print(f"Verified {len(paths)} extension tables and the holdout summary")
    if args.opportunities:
        expected_dir = args.expected / "opportunities"
        replay_dir = args.replayed / "opportunities"
        names = sorted(path.name for path in expected_dir.iterdir()
                       if path.name.endswith((".csv", ".csv.gz")))
        for name in names:
            pd.testing.assert_frame_equal(pd.read_csv(expected_dir / name),
                                          pd.read_csv(replay_dir / name),
                                          check_exact=False, rtol=1e-7, atol=1e-8, obj=name)
        compare_value(read_json(expected_dir / "summary.json"),
                      read_json(replay_dir / "summary.json"), "opportunities.summary")
        print(f"Verified {len(names)} opportunity tables and the summary")
    print(f"Verified {len(TABLES)} tables and the numerical summary")


if __name__ == "__main__":
    main()
