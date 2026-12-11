"""Charts for the funding-opportunity supplement."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from opportunities import OUTPUT

COLORS = {"Binance": "#175673", "Hyperliquid": "#B34D16"}
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9,
    "axes.spines.top": False, "axes.spines.right": False,
})


def plot_events(root):
    fig, axes = plt.subplots(1, 2, figsize=(8.7, 2.8), sharey=True)
    for ax, venue, file in zip(
        axes, COLORS, ("entry_events.csv.gz", "hyperliquid_entry_events.csv.gz"), strict=True,
    ):
        events = pd.read_csv(root / file, parse_dates=["entry"])
        outcomes = events.loc[(events.holding_days == 30) & (events.entry >= "2026-07-01")]
        ax.plot(outcomes.entry, outcomes.excess_pnl, color=COLORS[venue], lw=1.4)
        ax.axhline(0, color="#3B4654", lw=.65)
        ax.set_title(venue)
        ax.xaxis.set_major_locator(mdates.MonthLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%m.%Y"))
        ax.grid(axis="y", alpha=.22)
    axes[0].set_ylabel("Хедж минус Aave, USDT")
    fig.tight_layout()
    fig.savefig(root / "entry_outcomes.png", dpi=190)
    plt.close(fig)


def plot_allocation(root):
    table = pd.read_csv(root / "capital_allocation.csv")
    static = table.loc[table.strategy.eq("Static")]
    dynamic = table.loc[table.strategy.eq("Adaptive")]
    fig, (left, right) = plt.subplots(1, 2, figsize=(8.7, 2.55))
    x = np.arange(3)
    labels = [f"{share:.0%}" for share in static.spot_share]
    for name, frame, color, offset in (
        ("Статический хедж", static, "#175673", -.18),
        ("V1", dynamic, "#B34D16", .18),
    ):
        left.bar(x + offset, frame.net_pnl, label=name, color=color, width=.34)
        right.plot(x, frame.peak_leverage, label=name, color=color, marker="o")
    right.axhline(20, lw=.75, ls="--", color="#6A727F")
    right.annotate("Уровень 20×", xy=(.05, 20), xytext=(0.05, 16.8), color="#526679",
                   fontsize=8, ha="left")
    left.axhline(0, lw=.7, color="#485865")
    for ax, label in [(left, "Чистый PnL, USDT"), (right, "Пиковое mark-плечо, ×")]:
        ax.set_xticks(x, labels)
        ax.set_ylabel(label)
        ax.set_xlabel("Доля капитала в споте")
        ax.grid(axis="y", alpha=.2)
    left.legend(frameon=False, fontsize=8, loc="lower left")
    fig.tight_layout()
    fig.savefig(root / "capital_allocation.png", dpi=190)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    opts = parser.parse_args()
    plot_events(opts.output)
    plot_allocation(opts.output)
