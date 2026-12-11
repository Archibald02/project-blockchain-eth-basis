"""Benchmark identical historical replays through Fractal.run and Fractal.step."""
from statistics import median
from time import perf_counter

import numpy as np
from fractal import __version__

from accounting import record_pair
from backtest import SPLIT
from market import load, observations
from strategy import CarryParams, CarryStrategy


def main():
    history = observations(load().loc[SPLIT:], 14)

    def native():
        strategy = CarryStrategy(params=CarryParams(entry=.04, vol_limit=.7757378149382741))
        return strategy.run(history).to_dataframe().net_balance.to_numpy()

    def selected_fields():
        strategy = CarryStrategy(params=CarryParams(entry=.04, vol_limit=.7757378149382741))
        values, _ = record_pair(strategy, history)
        return values.nav.to_numpy()

    times = {"Fractal.run": [], "Fractal.step + required fields": []}
    for _ in range(5):
        for label, replay in zip(times, (native, selected_fields), strict=True):
            start = perf_counter()
            result = replay()
            times[label].append(perf_counter() - start)
            if label == "Fractal.run":
                reference = result
            else:
                np.testing.assert_allclose(result, reference, rtol=0, atol=1e-8)
    medians = {label: median(values) for label, values in times.items()}
    print(f"Fractal {__version__} · {len(history)} hourly observations · median of 5 replays")
    for label, value in medians.items():
        print(f"{label}: {value:.3f} s")
    print(f"Speedup: {medians['Fractal.run'] / medians['Fractal.step + required fields']:.2f}×")


if __name__ == "__main__":
    main()
