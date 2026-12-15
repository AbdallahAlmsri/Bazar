"""Draws the Experiment 2 chart from docs/results/exp2_*.csv  ->  docs/results/experiment2.png"""
import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "results")
ON, OFF = "#2f6fdb", "#d9534f"


def read(name):
    with open(os.path.join(RESULTS, name)) as f:
        return list(csv.DictReader(f))


def annotate(ax, bars):
    for bar in bars:
        ax.annotate(f"{bar.get_height():.1f}", (bar.get_x() + bar.get_width() / 2, bar.get_height()),
                    ha="center", va="bottom", fontsize=8)


def main():
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 4.4), gridspec_kw={"width_ratios": [1, 1.3]})

    on, off = read("exp2_consistency_invalidation-on.csv"), read("exp2_consistency_invalidation-off.csv")
    names = ["stock\n(primary)", "stock\n(backup)", "price", "purchase"]
    x = range(len(on))
    annotate(left, left.bar([i - 0.2 for i in x], [int(r["stale_reads"]) for r in off], 0.4,
                            color=OFF, label="invalidation off"))
    annotate(left, left.bar([i + 0.2 for i in x], [int(r["stale_reads"]) for r in on], 0.4,
                            color=ON, label="invalidation on"))
    left.set_xticks(list(x))
    left.set_xticklabels(names)
    left.set_ylabel(f"stale reads out of {on[0]['rounds']} rounds")
    left.set_title("Reads that returned old data after a write", fontsize=10)
    left.set_ylim(0, 64)
    left.legend(loc="upper center", ncol=2)

    lat_on = {r["metric"]: float(r["mean_ms"]) for r in read("exp2_latency_invalidation-on.csv")}
    lat_off = {r["metric"]: float(r["mean_ms"]) for r in read("exp2_latency_invalidation-off.csv")}
    labels = [("read, cache hit", "read:\ncache hit"), ("read, cold miss", "read:\ncold miss"),
              ("read, miss right after a write", "read: miss\nafter a write"),
              ("write on the primary (catalog update)", "catalog\nwrite"),
              ("purchase through the front-end", "purchase")]
    x = list(range(len(labels)))
    annotate(right, right.bar([i - 0.2 for i, (k, _) in zip(x, labels) if k in lat_off],
                              [lat_off[k] for k, _ in labels if k in lat_off], 0.4, color=OFF,
                              label="invalidation off"))
    annotate(right, right.bar([i + 0.2 for i in x], [lat_on[k] for k, _ in labels], 0.4, color=ON,
                              label="invalidation on"))
    right.set_xticks(x)
    right.set_xticklabels([n for _, n in labels])
    right.set_ylabel("mean response time (ms)")
    right.set_title("Cost of keeping the cache consistent", fontsize=10)
    right.legend()
    fig.tight_layout()
    out = os.path.join(RESULTS, "experiment2.png")
    fig.savefig(out, dpi=150)
    print("wrote", out)


if __name__ == "__main__":
    main()
