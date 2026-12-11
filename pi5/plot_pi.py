"""Run ON THE LAPTOP after copying results.csv back from the Pi.
Makes pi_measured_vs_published.png/.pdf and pi_summary.csv: published (Nyun)
vs measured prefill and decode speed, mean +- sd over the kept runs.

Usage (from llm-ms/demo):
  ..\\index_compare\\.venv\\Scripts\\python.exe pi_bench\\plot_pi.py pi_bench\\results.csv
"""
import glob, json, sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

HERE = Path(__file__).resolve().parent
SNAP = glob.glob(str(HERE.parent / "web" / "assets" / "pi" / "snapshot-*.json"))[0]

# filename substring (lower case) -> catalogue variant id
TARGETS = {
    "phi-3.5-mini": "microsoft/Phi-3.5-mini-instruct||Q4_0_4_4",
    "olmoe-1b-7b": "allenai/OLMoE-1B-7B-0924||Q4_0_4_4",
    "qwen2.5-1.5b": "Qwen/Qwen2.5-1.5B||Q4_0_4_4",
}
LLAMA = "meta-llama/Llama-3.2-1B||"
LABEL = {TARGETS["phi-3.5-mini"]: "Phi-3.5\nmini", TARGETS["olmoe-1b-7b"]: "OLMoE\n1B-7B",
         TARGETS["qwen2.5-1.5b"]: "Qwen2.5\n1.5B"}
LABEL[LLAMA + "Q4_0_4_4"] = "Llama-3.2-1B\nQ4_0_4_4"
LABEL[LLAMA + "Q8_0"] = "Llama-3.2-1B\nQ8_0"


def variant_of(fname):
    f = fname.lower()
    if "llama-3.2-1b" in f:  # two variants of the same model: Q4_0_4_4 file name also says from-Q8_0
        return LLAMA + ("Q4_0_4_4" if "q4_0_4_4" in f else "Q8_0")
    for k, v in TARGETS.items():
        if k in f:
            return v
    return None


def main(csv_path):
    pub = {v["variant"]: v for v in json.load(open(SNAP))["variants"]}
    df = pd.read_csv(csv_path)
    df = df[df["kept"] == 1].copy()
    df["variant"] = df["file"].map(variant_of)
    df = df.dropna(subset=["variant"])

    rows = []
    for var, g in df.groupby("variant"):
        p = pub[var]
        r = {"variant": var, "n_runs": len(g), "sha256": g["sha256"].iloc[0]}
        for k in ("prefill", "decode"):
            m, s = g[f"{k}_tps"].mean(), g[f"{k}_tps"].std(ddof=1)
            r.update({f"{k}_published": p[k], f"{k}_mean": round(m, 3), f"{k}_sd": round(s, 3),
                      f"{k}_drift_pct": round(100 * (m - p[k]) / p[k], 1)})
        r["decode_meets_10"] = r["decode_mean"] >= 10
        rows.append(r)
    summ = pd.DataFrame(rows).sort_values("decode_published")
    summ.to_csv(HERE / "pi_summary.csv", index=False)
    print(summ.to_string(index=False))

    fig, axes = plt.subplots(1, 2, figsize=(7, 2.6))
    for ax, k in zip(axes, ("prefill", "decode")):
        x = range(len(summ))
        ax.bar([i - 0.2 for i in x], summ[f"{k}_published"], 0.38, label="Published (Nyun)", color="#9aa5b1")
        ax.bar([i + 0.2 for i in x], summ[f"{k}_mean"], 0.38, yerr=summ[f"{k}_sd"], capsize=3,
               label="Measured (our Pi 5)", color="#2f6fb0")
        ax.set_xticks(list(x))
        ax.set_xticklabels([LABEL[v] for v in summ["variant"]], fontsize=7)
        ax.set_title(f"{k.capitalize()} (tokens/s)", fontsize=9)
        if k == "decode":
            ax.axhline(10, ls="--", lw=0.8, color="#b03030")
            ax.axhline(4, ls=":", lw=0.8, color="#b03030")
        ax.tick_params(axis="y", labelsize=7)
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=2, fontsize=7, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    for ext in ("png", "pdf"):
        fig.savefig(HERE / f"pi_measured_vs_published.{ext}", dpi=300)
    print("wrote", HERE / "pi_measured_vs_published.png")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else HERE / "results.csv")
