"""Static, publication-ready figures for the results section."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from strategy import INITIAL

COLORS = {
    "Adaptive": "#16546E", "Static": "#B34D16", "Fractal bands": "#7264A4",
    "Opportunity": "#13796F", "Aave V3 USDC": "#355733",
}
LABELS = {
    "Adaptive": "Гибрид V1", "Static": "Статический хедж", "Fractal bands": "Fractal",
    "Opportunity": "Порог Aave", "Aave V3 USDC": "Пассивный Aave",
}

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10,
    "axes.spines.top": False, "axes.spines.right": False, "axes.labelcolor": "#24364B",
})


def plot_equity(nav, output: Path):
    fig, axes = plt.subplots(2, 1, figsize=(8.7, 4.35), sharex=True,
                             gridspec_kw={"height_ratios": [1.3, 1]})
    for name in nav.columns:
        style = "--" if name == "Opportunity" else "-"
        axes[0].plot(nav.index, (nav[name] / INITIAL - 1) * 100, color=COLORS[name],
                     label=LABELS[name], lw=1.55, ls=style)
        axes[1].plot(nav.index, (nav[name] / nav[name].cummax() - 1) * 100,
                     color=COLORS[name], lw=1.25, ls=style)
    axes[0].set_ylabel("Доходность, %")
    axes[1].set_ylabel("Просадка, %")
    axes[0].legend(ncol=3, loc="upper left", frameon=False, fontsize=9, columnspacing=1)
    for axis in axes:
        axis.grid(axis="y", alpha=.25)
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    fig.tight_layout()
    fig.savefig(output / "equity.png", dpi=165)
    plt.close(fig)


def plot_robustness(decision, scenarios, output: Path):
    fig, axes = plt.subplots(1, 2, figsize=(8.7, 2.8))
    left, right = axes
    left.plot(decision.index, decision.funding_per_total_capital * 100,
              label="Ожидаемый funding", color=COLORS["Adaptive"])
    left.plot(decision.index, decision.entry_hurdle * 100,
              label="Aave + издержки", color=COLORS["Opportunity"])
    left.set_ylabel("% годовых на весь капитал")
    left.xaxis.set_major_locator(mdates.MonthLocator())
    left.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    for name in ("Adaptive", "Static"):
        rows = scenarios.loc[scenarios.strategy == name]
        right.plot(rows.cost_multiple, rows.net_pnl, color=COLORS[name], marker="o",
                   markersize=4, label=LABELS[name])
    right.set_xlabel("Множитель торговых издержек")
    right.set_ylabel("Чистый PnL, USDT")
    for axis in axes:
        axis.axhline(0, color="#667788", lw=.7)
        axis.grid(axis="y", alpha=.22)
        axis.legend(frameon=False, fontsize=8.5)
    fig.tight_layout()
    fig.savefig(output / "robustness.png", dpi=165)
    plt.close(fig)
