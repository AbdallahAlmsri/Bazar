"""Draws the Experiment 1 chart from docs/results/summary_*.csv  ->  docs/results/experiment1_latency.png

  python scripts/plot_results.py                 single catalog and order container
  python scripts/plot_results.py --prefix repl-  the replicated stack (LABEL_PREFIX=repl- when running)
"""
import argparse
import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "results")
OPS = ["info", "search", "buy"]
OP_NAMES = {"info": "query by item", "search": "search by topic", "buy": "purchase"}


def load(label):
    with open(os.path.join(RESULTS, f"summary_{label}.csv")) as f:
        return {r["op"]: float(r["mean_ms"]) for r in csv.DictReader(f)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="")
    prefix = ap.parse_args().prefix
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for ax, view, title in zip(axes, ("net", "host"),
                               ("Client inside the Docker network", "Client on the host (via Docker Desktop)")):
        off, on = load(f"{prefix}{view}-no-cache"), load(f"{prefix}{view}-with-cache")
        x = range(len(OPS))
        bars_off = ax.bar([i - 0.2 for i in x], [off[o] for o in OPS], 0.4, label="without cache", color="#b0b7c3")
        bars_on = ax.bar([i + 0.2 for i in x], [on[o] for o in OPS], 0.4, label="with cache", color="#2f6fdb")
        for bar in list(bars_off) + list(bars_on):
            ax.annotate(f"{bar.get_height():.1f}", (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                        ha="center", va="bottom", fontsize=8)
        ax.set_xticks(list(x))
        ax.set_xticklabels([OP_NAMES[o] for o in OPS])
        ax.set_ylabel("mean response time (ms)")
        ax.set_title(title, fontsize=10)
        ax.legend()
    fig.tight_layout()
    out = os.path.join(RESULTS, f"{prefix}experiment1_latency.png")
    fig.savefig(out, dpi=150)
    print("wrote", out)


if __name__ == "__main__":
    main()
