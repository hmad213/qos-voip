# Generate project plots with matplot from results/matrix/summary.json.
import argparse
import json
import os
import statistics
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def mean(vals):
    return statistics.fmean(vals) if vals else 0.0


def plot_late_loss_vs_buffer(imp_rows, out_dir):
    buffers = sorted({r["buffer_ms"] for r in imp_rows})
    jitters = sorted({r["net_jitter_ms"] for r in imp_rows})

    fig, ax = plt.subplots(figsize=(7.5, 4.6))
    for j in jitters:
        ys = [
            mean([r["late_loss_pct"] for r in imp_rows
                  if r["net_jitter_ms"] == j and r["buffer_ms"] == b])
            for b in buffers
        ]
        ax.plot(buffers, ys, marker="o", linewidth=2, label=f"NetEm jitter = {j} ms")

    ax.set_title("Late Packet Loss vs. Jitter Buffer Size")
    ax.set_xlabel("Jitter Buffer Delay (ms)")
    ax.set_ylabel("Late Packet Loss (%)")
    ax.set_xticks(buffers)
    ax.set_ylim(bottom=-0.2)
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "late_loss_vs_buffer.png"), dpi=160)
    plt.close(fig)


def plot_mos_vs_loss(imp_rows, out_dir, ref_buffer=80.0):
    sub = [r for r in imp_rows if r["buffer_ms"] == ref_buffer]
    losses = sorted({r["net_loss_pct"] for r in sub})
    jitters = sorted({r["net_jitter_ms"] for r in sub})

    fig, ax = plt.subplots(figsize=(7.5, 4.6))
    for j in jitters:
        ys = [
            mean([r["mos"] for r in sub
                  if r["net_jitter_ms"] == j and r["net_loss_pct"] == l])
            for l in losses
        ]
        ax.plot(losses, ys, marker="s", linewidth=2, label=f"NetEm jitter = {j} ms")

    ax.axhline(4.0, color="green", linestyle=":", linewidth=1.2, label="Good threshold (MOS 4.0)")
    ax.axhline(3.6, color="orange", linestyle=":", linewidth=1.2, label="Fair threshold (MOS 3.6)")
    ax.set_title(f"E-Model MOS vs. Network Packet Loss (Buffer = {ref_buffer:.0f} ms)")
    ax.set_xlabel("Network Packet Loss (%)")
    ax.set_ylabel("Mean Opinion Score (MOS)")
    ax.set_xticks(losses)
    ax.set_ylim(1.0, 4.6)
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "mos_vs_loss.png"), dpi=160)
    plt.close(fig)


def plot_priority_comparison(cong_rows, out_dir):
    by_mode = defaultdict(list)
    for r in cong_rows:
        by_mode[r["prio_mode"]].append(r)

    modes = ["fifo_off", "ef_prio_on"]
    labels = ["FIFO Baseline\n(Priority Off)", "Strict Priority\n(DSCP EF 0xB8)"]
    loss_vals = [mean([r["effective_loss_pct"] for r in by_mode[m]]) for m in modes]
    owd_vals = [mean([r["owd_mean_ms"] for r in by_mode[m]]) for m in modes]
    mos_vals = [mean([r["mos"] for r in by_mode[m]]) for m in modes]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.5, 4.4))

    x = [0, 1]
    w = 0.35
    b1 = ax1.bar([i - w / 2 for i in x], loss_vals, width=w, color="#d9534f", label="Effective Loss (%)")
    b2 = ax1.bar([i + w / 2 for i in x], owd_vals, width=w, color="#f0ad4e", label="Mean OWD (ms)")
    ax1.set_title("Loss & One-Way Delay Under 120% UDP Load")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.grid(True, axis="y", linestyle="--", alpha=0.5)
    ax1.legend()
    for bar in list(b1) + list(b2):
        h = bar.get_height()
        ax1.annotate(f"{h:.1f}", (bar.get_x() + bar.get_width() / 2, h),
                     ha="center", va="bottom", fontsize=9)

    b3 = ax2.bar(x, mos_vals, width=0.45, color=["#777777", "#2e7d32"])
    ax2.axhline(4.0, color="green", linestyle=":", linewidth=1.2, label="Good (4.0)")
    ax2.set_title("Voice Quality (MOS) Under 120% UDP Load")
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels)
    ax2.set_ylabel("Mean Opinion Score (MOS)")
    ax2.set_ylim(1.0, 4.6)
    ax2.grid(True, axis="y", linestyle="--", alpha=0.5)
    ax2.legend()
    for bar in b3:
        h = bar.get_height()
        ax2.annotate(f"{h:.2f}", (bar.get_x() + bar.get_width() / 2, h),
                     ha="center", va="bottom", fontsize=10, fontweight="bold")

    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "priority_on_vs_off.png"), dpi=160)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--summary", default="results/matrix/summary.json")
    p.add_argument("--out-dir", default="docs/figures")
    args = p.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    with open(args.summary) as f:
        rows = json.load(f)

    imp_rows = [r for r in rows if r.get("group") == "impairment"]
    cong_rows = [r for r in rows if r.get("group") == "congestion"]

    if imp_rows:
        plot_late_loss_vs_buffer(imp_rows, args.out_dir)
        plot_mos_vs_loss(imp_rows, args.out_dir)
    if cong_rows:
        plot_priority_comparison(cong_rows, args.out_dir)
    print(f"Plots written to {args.out_dir}/")


if __name__ == "__main__":
    main()
