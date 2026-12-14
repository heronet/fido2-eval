#!/usr/bin/env python3
"""Plot threshold changes and response times from the retrofit CSVs."""

import argparse
import csv
from bisect import bisect_right
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Patch


BLUE = "#1f77b4"
ORANGE = "#ff7f0e"
REQUESTS = {
    "applied": ("Request applied", BLUE, "-"),
    "denied_after_wait": ("Request denied", ORANGE, "--"),
}


def configure_style():
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["DejaVu Serif"],
        "font.size": 9,
        "axes.labelsize": 9,
        "axes.titlesize": 9,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "legend.fontsize": 8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.linewidth": 0.6,
        "lines.linewidth": 1.3,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "savefig.dpi": 300,
    })


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def save_figure(fig, output, name):
    for suffix in ("pdf", "png"):
        path = output / f"{name}.{suffix}"
        fig.savefig(path, facecolor="white")
        print(path)
    plt.close(fig)


def plot_timeline(rows, requests, output):
    runs = ("active-1", "active-2", "active-3", "no-touch-1")
    fig, axes = plt.subplots(4, 1, sharex=True, figsize=(7.16, 3.05))
    fig.subplots_adjust(left=0.158, right=0.98, bottom=0.17, top=0.86, hspace=0.25)

    for ax, run in zip(axes, runs):
        readings = [r for r in rows if r["run"] == run]
        events = [r for r in requests if r["run"] == run]
        if not readings or not events:
            raise ValueError(f"Missing readings or requests for {run}")

        ax.set(xlim=(-0.5, 60), ylim=(29.56, 31.44), yticks=[30, 31])
        ax.tick_params(axis="y", length=0, pad=5)
        ax.tick_params(axis="x", length=3.5 if ax is axes[-1] else 0)
        ax.spines["left"].set_visible(False)
        ax.spines["bottom"].set_visible(ax is axes[-1])
        ax.set_axisbelow(True)
        ax.grid(color="0.9", linewidth=0.5)
        label = "No touch" if run == "no-touch-1" else f"Active {run[-1]}"
        ax.text(-0.065, 0.5, label, transform=ax.transAxes, va="center", ha="right")

        for event in events:
            start, end = float(event["begin_s"]), float(event["end_s"])
            _, color, style = REQUESTS[event["outcome"]]
            ax.axvspan(start, end, facecolor=to_rgba(color, 0.16), linewidth=0)
            ax.axvline(end, color=color, linestyle=style)
            if event["outcome"] == "denied_after_wait":
                requested = float(event["requested_C"])
                observed = float(event["observed_C"])
                ax.text((start + end) / 2, requested,
                        f"{event['jobs_inside']} reports during request",
                        ha="center", va="center", fontsize=7.5)
                ax.text(end + 1, requested,
                        f"{requested:g} °C requested; {observed:g} °C retained",
                        va="center", fontsize=7.5)

        ax.scatter([float(r["time_s"]) for r in readings],
                   [int(r["threshold_mdegc"]) / 1000 for r in readings],
                   s=9.4, color="black", linewidths=0, zorder=4, clip_on=False)

    axes[-1].set_xticks(range(0, 61, 10))
    axes[-1].set_xlabel("Time from first scheduled release (s)")
    handles = [Line2D([], [], linestyle="none", marker="o", color="black",
                      markersize=3.5, label="Reported threshold (°C)")]
    for label, color, style in REQUESTS.values():
        handles.append(Patch(facecolor=to_rgba(color, 0.16), edgecolor=color,
                             linewidth=0.9, linestyle=style, label=label))
    fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, 0.99),
               ncol=3, frameon=False, columnspacing=2.2, handlelength=2.5)
    save_figure(fig, output, "retrofit-timeline")


def plot_response(rows, output):
    fig, ax = plt.subplots(figsize=(3.5, 2.55))
    fig.subplots_adjust(left=0.17, right=0.95, bottom=0.21, top=0.84)
    series = (
        ("baseline", "Baseline", "0.4", ":", 4),
        ("idle", "FIDO2 idle", BLUE, "-", 2),
        ("active", "FIDO2 active", ORANGE, "--", 3),
    )
    for mode, label, color, style, order in series:
        values = sorted(float(r["response_ms"]) for r in rows
                        if r["run"].startswith(mode + "-"))
        if not values:
            raise ValueError(f"Missing readings for {mode}")
        x = sorted(set(values) | {0.3, 75})
        n = len(values)
        y = [100 * (n - bisect_right(values, t)) / n for t in x]
        ax.step(x, y, where="post", label=label, color=color,
                linestyle=style, zorder=order)

    ax.set(xlim=(0.3, 75), ylim=(-0.12, 7.4), yticks=[0, 2, 4, 6])
    ax.set_xticks([0.3, 15, 30, 45, 60, 75], ["0.3", "15", "30", "45", "60", "75"])
    ax.set_xlabel("Application response time, t (ms)")
    ax.set_ylabel("Reports above t (%)")
    ax.grid(color="0.9", linewidth=0.5)
    ax.set_axisbelow(True)
    fig.legend(loc="upper center", bbox_to_anchor=(0.5, 0.99), ncol=3,
               frameon=False, columnspacing=1, handlelength=1.8, handletextpad=0.5)
    save_figure(fig, output, "response-tail")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stats", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = read_csv(args.stats / "readings.csv")
    requests = read_csv(args.stats / "requests.csv")
    configure_style()
    args.output.mkdir(parents=True, exist_ok=True)
    plot_timeline(rows, requests, args.output)
    plot_response(rows, args.output)


if __name__ == "__main__":
    main()
