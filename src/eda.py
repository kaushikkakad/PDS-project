"""Generate descriptive statistics and EDA figures for the C-MAPSS FD001 study."""
from __future__ import annotations

import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .cmapss import ROOT, SENSOR_COLUMNS, SETTING_COLUMNS, load_test, load_train


def main() -> None:
    out = ROOT / "reports" / "generated"
    out.mkdir(parents=True, exist_ok=True)
    frame = load_train("FD001")
    test_frame, test_rul = load_test("FD001")
    engine_lengths = frame.groupby("unit")["cycle"].max()
    numeric = frame.drop(columns=["unit"])
    sensor_variance = frame[SENSOR_COLUMNS].var().sort_values(ascending=False)
    varying = sensor_variance[sensor_variance > 1e-10]
    constant = sensor_variance[sensor_variance <= 1e-10]

    summary = {
        "dataset": "NASA C-MAPSS FD001 training trajectories",
        "rows": int(len(frame)),
        "engines": int(frame["unit"].nunique()),
        "official_test_rows": int(len(test_frame)),
        "official_test_engines": int(test_frame["unit"].nunique()),
        "official_test_rul_uncapped_min_median_max": [
            float(np.min(test_rul)), float(np.median(test_rul)), float(np.max(test_rul))
        ],
        "raw_input_features_excluding_engine_id_and_target": int(1 + len(SETTING_COLUMNS) + len(SENSOR_COLUMNS)),
        "derived_target_features": 1,
        "raw_sensor_features": len(SENSOR_COLUMNS),
        "operating_setting_features": len(SETTING_COLUMNS),
        "missing_cells": int(frame.isna().sum().sum()),
        "duplicate_rows": int(frame.duplicated().sum()),
        "constant_sensors": constant.index.tolist(),
        "variable_sensors": varying.index.tolist(),
        "engine_length_cycles": {
            "min": int(engine_lengths.min()), "median": float(engine_lengths.median()),
            "max": int(engine_lengths.max()),
        },
        "rul_capped_at_125_cycles": {
            "min": int(frame["rul"].clip(upper=125).min()),
            "median": float(frame["rul"].clip(upper=125).median()),
            "max": int(frame["rul"].clip(upper=125).max()),
            "rows_at_cap": int((frame["rul"] >= 125).sum()),
        },
    }
    (out / "fd001_eda_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    pd.DataFrame({"feature": sensor_variance.index, "variance": sensor_variance.values,
                  "constant": sensor_variance.values <= 1e-10}).to_csv(
        out / "fd001_sensor_variance.csv", index=False
    )

    fig, axes = plt.subplots(1, 2, figsize=(10, 4.3))
    axes[0].hist(engine_lengths, bins=14, color="#147D92", edgecolor="white")
    axes[0].set(xlabel="Trajectory length (cycles)", ylabel="Engines", title="Engine trajectory lengths")
    capped_rul = frame["rul"].clip(upper=125)
    axes[1].hist(capped_rul, bins=np.arange(0, 136, 5), color="#D6633D", edgecolor="white")
    axes[1].set(xlabel="Training RUL label (cycles; capped at 125)", ylabel="Cycle rows",
                title="Capped training-label distribution")
    for ax in axes: ax.grid(axis="y", alpha=.2)
    fig.tight_layout(); fig.savefig(out / "fd001_eda_distributions.png", dpi=180); plt.close(fig)

    corr_columns = SETTING_COLUMNS + SENSOR_COLUMNS
    corr = frame[corr_columns].corr()
    fig, ax = plt.subplots(figsize=(10, 8))
    image = ax.imshow(corr, cmap="coolwarm", vmin=-1, vmax=1, interpolation="nearest")
    ax.set_xticks(range(len(corr_columns)), corr_columns, rotation=90, fontsize=7)
    ax.set_yticks(range(len(corr_columns)), corr_columns, fontsize=7)
    ax.set_title("Operating settings and sensor correlation matrix")
    fig.colorbar(image, ax=ax, shrink=.78, label="Pearson correlation")
    fig.tight_layout(); fig.savefig(out / "fd001_eda_correlation.png", dpi=180); plt.close(fig)

    # Standardize each sensor for visualization only so channels on different
    # native scales can be compared in a single box-plot panel.
    chosen = varying.head(8).index.tolist()
    fig, ax = plt.subplots(figsize=(9, 4.8))
    normalized = [(frame[c] - frame[c].mean()) / frame[c].std() for c in chosen]
    ax.boxplot(normalized, tick_labels=chosen, showfliers=True,
               patch_artist=True, boxprops={"facecolor": "#B8DCE2"},
               medianprops={"color": "#D6633D", "linewidth": 1.5})
    ax.set(ylabel="Standardized sensor value (EDA only)", title="Eight varying sensors on a common scale")
    ax.tick_params(axis="x", rotation=35); ax.grid(axis="y", alpha=.2)
    fig.tight_layout(); fig.savefig(out / "fd001_eda_sensor_boxplots.png", dpi=180); plt.close(fig)

    selected_sensors = varying.head(3).index.tolist()
    sample_units = [1, 25, 50, 75, 100]
    fig, axes = plt.subplots(len(selected_sensors), 1, figsize=(9, 7), sharex=True)
    for ax, sensor in zip(np.atleast_1d(axes), selected_sensors):
        for unit in sample_units:
            engine = frame[frame["unit"].eq(unit)]
            ax.plot(engine["cycle"], engine[sensor], linewidth=1.0, alpha=.8, label=f"Engine {unit}")
        ax.set_ylabel(sensor); ax.grid(alpha=.2)
    axes[0].legend(ncol=5, fontsize=7, frameon=False)
    axes[-1].set_xlabel("Cycle")
    fig.suptitle("Example sensor trajectories for five FD001 engines", y=1.01)
    fig.tight_layout(); fig.savefig(out / "fd001_eda_trajectories.png", dpi=180, bbox_inches="tight"); plt.close(fig)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
