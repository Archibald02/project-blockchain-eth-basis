"""Show the economic entry floor and compare it with each asset's funding signal."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from extension import OUTPUT


def plot_extension(output=OUTPUT):
    table = pd.read_csv(output / "break_even.csv")
    fig, axes = plt.subplots(1, 2, figsize=(8.7, 2.85), gridspec_kw={"width_ratios": [1, 1.1]})
    grid = table.loc[table.aave_apy.eq(.04)].pivot(
        index="capital_usdt", columns="holding_days", values="required_annual_funding",
    ) * 100
    values = grid.to_numpy()
    axes[0].imshow(values, cmap="Blues", aspect="auto", vmin=0, vmax=values.max())
    for y, row in enumerate(values):
        for x, value in enumerate(row):
            foreground = "white" if value > .62 * values.max() else "#172D41"
            axes[0].text(x, y, f"{value:.1f}", ha="center", va="center", color=foreground,
                         fontsize=8.5)
    axes[0].set_xticks(range(len(grid.columns)), grid.columns)
    axes[0].set_yticks(range(len(grid.index)), [f"{value:,}".replace(",", " ") for value in grid.index])
    axes[0].set_xlabel("Горизонт удержания, дней")
    axes[0].set_ylabel("Капитал, USDT")
    axes[0].set_title("Порог funding при Aave APY 4 %", fontsize=10)

    for symbol, color in [("ETHUSDT", "#16546E"), ("BTCUSDT", "#B34D16")]:
        data = pd.read_csv(output / f"{symbol.lower()}_hurdle_daily.csv", parse_dates=["timestamp"])
        axes[1].plot(data.timestamp, 100 * data.forecast_perp_funding, label=symbol[:3],
                     color=color, lw=1.6)
    axes[1].plot(data.timestamp, 100 * data.funding_entry_floor, label="Порог входа",
                 color="#13796F", lw=1.6, ls="--")
    axes[1].xaxis.set_major_locator(mdates.DayLocator(interval=4))
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    axes[1].set_title("Сигналы на новой выборке", fontsize=10)
    axes[1].set_ylabel("Funding на номинал шорта, % годовых")
    axes[1].grid(axis="y", alpha=.2)
    axes[1].legend(loc="center right", fontsize=8, frameon=False)
    for ax in axes:
        ax.tick_params(axis="both", labelsize=8)
    fig.tight_layout()
    fig.savefig(output / "break_even.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    plot_extension(parser.parse_args().output)
