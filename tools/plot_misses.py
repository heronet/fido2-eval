#!/usr/bin/env python3
"""Plot the two intervals of each missed application deadline."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

LOADS = (
    ("light", "Light", "0.35", "^"),
    ("30pct", "30%", "#1f77b4", "o"),
    ("70pct", "70%", "#ff7f0e", "s"),
)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def collect(root):
    groups = {key: [] for key, *_ in LOADS}
    counts = {key: set() for key in groups}
    runs = read_csv(root / "scheduling-report" / "runs.csv")
    for run in runs:
        if run["priority_order"] != "fido_higher" or run["condition"] != "active":
            continue
        folder = root / "scheduling-fido-high" / run["run"]
        data = read_csv(folder / "workload-samples.csv")
        fw = json.loads((folder / "metadata.json").read_text())["firmware"]
        if len(data) != int(run["samples"]) or int(run["dropped_samples"]):
            raise ValueError(f"Incomplete trace: {folder}")
        if fw["deadline_ticks"] * 10 != fw["tick_hz"]:
            raise ValueError(f"Expected a 100 ms deadline: {folder}")
        hz = fw["clock_hz"]
        missed = []
        for row in data:
            j = int(row["lateness_units"])
            e = int(row["execution_units"])
            r = int(row["response_units"])
            if j + e != r:
                raise ValueError(f"Inconsistent timestamps: {folder}")
            if 10 * r > hz:
                missed.append((1000 * j / hz, 1000 * e / hz))
        if len(missed) != int(run["deadline_misses"]):
            raise ValueError(f"Incorrect miss count: {folder}")
        key = run["load"]
        groups[key].extend(missed)
        counts[key].add(run["repetition"])
    if len([r for r in runs if r["priority_order"] == "fido_higher"
            and r["condition"] == "active"]) != 9 or any(
            s != {"1", "2", "3"} for s in counts.values()):
        raise ValueError("Expected three active runs at each load")
    return groups


def approval_components(root, output):
    with (output / "approval_components.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["higher_priority", "load", "n", "pin_ms",
                         "adjusted_assertion_ms", "gate_ms", "latency_ms"])
        for priority in ("app", "fido"):
            folder = root / f"scheduling-{priority}-high"
            for key, label, *_ in LOADS:
                paths = sorted(folder.glob(f"*-{key}-*-active/latency.csv"))
                if len(paths) != 3:
                    raise ValueError(f"Expected three active runs for {priority}/{key}")
                values = []
                for path in paths:
                    for row in read_csv(path):
                        if (row["warmup"], row["success"], row["workload_overlap"]) != ("0", "1", "1"):
                            continue
                        pin = int(row["pin_exchange_ns"])
                        assertion = int(row["assertion_ns"]) - int(row["pre_event_ns"])
                        gate = int(row["gate_ns"])
                        total = int(row["event_excluded_ns"])
                        if pin + assertion + gate != total:
                            raise ValueError(f"Latency mismatch in {path}")
                        values.append((pin, assertion, gate, total))
                if not values:
                    raise ValueError(f"No complete approvals for {priority}/{key}")
                means = [sum(col) / len(values) / 1e6 for col in zip(*values)]
                writer.writerow([priority, label, len(values), *(f"{m:.6f}" for m in means)])


def plot(groups, output):
    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["DejaVu Serif"], "font.size": 9,
        "xtick.labelsize": 8, "ytick.labelsize": 8, "legend.fontsize": 8,
        "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.6,
        "pdf.fonttype": 42, "ps.fonttype": 42, "savefig.dpi": 300,
    })
    fig, ax = plt.subplots(figsize=(3.5, 2.78))
    fig.subplots_adjust(left=0.18, right=0.98, bottom=0.19, top=0.85)
    ax.plot([0, 100], [100, 0], ":", color="0.4", linewidth=1)
    ax.text(26, 30, "J + E = 100 ms", rotation=-16, va="center", ha="center",
            fontsize=7.5, color="0.35")
    for key, label, color, marker in LOADS:
        points = groups[key]
        late = sum(j > 100 for j, e in points)
        long = sum(j <= 100 and e > 100 for j, e in points)
        print(f"{label}: {len(points)} misses; J > D: {late}, "
              f"J <= D and E > D: {long}, both <= D: {len(points)-late-long}")
        ax.scatter(*zip(*points), label=label, edgecolors=color, marker=marker,
                   facecolors="none", linewidths=0.75, s=13, zorder=3)
    ax.set(xlim=(-5, 131), ylim=(-12, 300), xticks=[0, 25, 50, 75, 100, 125],
           yticks=[0, 50, 100, 150, 200, 250, 300],
           xlabel="Start-time lateness, J (ms)", ylabel="Execution interval, E (ms)")
    ax.set_axisbelow(True)
    ax.grid(color="0.9", linewidth=0.5)
    fig.legend(loc="upper center", bbox_to_anchor=(0.52, 0.99), ncol=3,
               frameon=False, columnspacing=1.5, handletextpad=0.25, handlelength=1.4)
    output.mkdir(parents=True, exist_ok=True)
    fig.savefig(output / "deadline_misses.pdf", facecolor="white")
    fig.savefig(output / "deadline_misses.png", facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--out", type=Path, default=Path("figures"))
    args = parser.parse_args()
    plot(collect(args.results), args.out)
    approval_components(args.results, args.out)
