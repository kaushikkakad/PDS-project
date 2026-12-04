"""Leakage-aware training and evaluation for the FD001 RUL study.

Validation engines are treated as censored trajectories: one cycle is selected
before failure and its known remaining life is sampled from 0..125 cycles. This
better represents the official test task than scoring the true terminal row,
whose target is always zero.
"""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .cmapss import ROOT, add_features, load_test, load_train, model_columns
from .metrics import score_predictions

CAP = 125
SEED = 42


def make_models() -> dict[str, object]:
    """Small, reproducible comparison of linear and tree ensemble baselines."""
    return {
        "ridge": make_pipeline(StandardScaler(), Ridge(alpha=10.0)),
        "random_forest": RandomForestRegressor(
            n_estimators=350, min_samples_leaf=2, max_features=0.8,
            n_jobs=-1, random_state=SEED,
        ),
        "extra_trees": ExtraTreesRegressor(
            n_estimators=350, min_samples_leaf=2, max_features=0.8,
            n_jobs=-1, random_state=SEED,
        ),
    }


def censored_validation_endpoints(
    frame: pd.DataFrame, units: np.ndarray, seed: int
) -> pd.DataFrame:
    """Select one pre-failure snapshot per engine with a reproducible RUL target."""
    rng = np.random.default_rng(seed)
    selected = []
    by_unit = frame[frame["unit"].isin(units)].groupby("unit", sort=True)
    for unit, rows in by_unit:
        max_cycle = int(rows["cycle"].max())
        max_censor_rul = min(CAP, max_cycle - 1)
        target_rul = int(rng.integers(0, max_censor_rul + 1))
        endpoint_cycle = max_cycle - target_rul
        selected.append(rows.loc[rows["cycle"].eq(endpoint_cycle)].iloc[-1])
    result = pd.DataFrame(selected).sort_values("unit").reset_index(drop=True)
    return result


def cross_validate(data: pd.DataFrame, columns: list[str]) -> tuple[dict, dict]:
    """Five-fold engine-grouped CV with a synthetic censored endpoint per engine."""
    splitter = GroupKFold(n_splits=5)
    predictions: dict[str, list[tuple[int, float, float]]] = {
        name: [] for name in make_models()
    }
    fold_details = []
    groups = data["unit"].to_numpy()
    for fold, (train_idx, valid_idx) in enumerate(
        splitter.split(data[columns], data["rul"], groups=groups), start=1
    ):
        train = data.iloc[train_idx]
        valid_units = np.sort(data.iloc[valid_idx]["unit"].unique())
        valid = censored_validation_endpoints(data, valid_units, SEED + fold)
        y = valid["rul"].to_numpy(dtype=float)
        for name, model in make_models().items():
            model.fit(train[columns], train["rul"])
            pred = np.clip(model.predict(valid[columns]), 0, CAP)
            predictions[name].extend(
                (int(unit), float(actual), float(estimate))
                for unit, actual, estimate in zip(valid["unit"], y, pred)
            )
        fold_details.append({"fold": fold, "train_engines": int(train["unit"].nunique()),
                             "validation_engines": int(len(valid_units))})

    metrics = {}
    prediction_frames = {}
    for name, values in predictions.items():
        rows = pd.DataFrame(values, columns=["unit", "actual_rul", "predicted_rul"])
        metrics[name] = score_predictions(rows["actual_rul"], rows["predicted_rul"])
        prediction_frames[name] = rows.sort_values("unit").reset_index(drop=True)
    return {"metrics": metrics, "folds": fold_details}, prediction_frames


def save_result_figures(test_predictions: pd.DataFrame, importance: pd.DataFrame,
                        cv_predictions: pd.DataFrame, cv_name: str,
                        output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    actual = test_predictions["actual_rul"].to_numpy()
    pred = test_predictions["predicted_rul"].to_numpy()
    limit = max(float(actual.max()), float(pred.max()), 1)

    fig, ax = plt.subplots(figsize=(7.4, 5.0))
    ax.scatter(actual, pred, alpha=0.72, color="#147D92", edgecolor="white", linewidth=0.35)
    ax.plot([0, limit], [0, limit], linestyle="--", color="#D6633D", label="Ideal prediction")
    ax.set(xlabel="Actual RUL (cycles)", ylabel="Predicted RUL (cycles)",
           title="FD001 official test: predicted vs actual RUL")
    ax.legend(frameon=False); ax.grid(alpha=0.2); fig.tight_layout()
    fig.savefig(output / "fd001_test_scatter.png", dpi=180); plt.close(fig)

    residual = pred - actual
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    axes[0].hist(residual, bins=18, color="#147D92", edgecolor="white")
    axes[0].axvline(0, color="#D6633D", linestyle="--")
    axes[0].set(xlabel="Prediction error (cycles; overestimate is positive)", ylabel="Engines",
                title="Official test error distribution")
    axes[1].scatter(actual, residual, alpha=0.72, color="#147D92", edgecolor="white", linewidth=0.3)
    axes[1].axhline(0, color="#D6633D", linestyle="--")
    axes[1].set(xlabel="Actual RUL (cycles)", ylabel="Prediction error (cycles)",
                title="Error by actual RUL")
    for ax in axes: ax.grid(alpha=0.2)
    fig.tight_layout(); fig.savefig(output / "fd001_test_error_analysis.png", dpi=180); plt.close(fig)

    top = importance.sort_values("importance").tail(15)
    fig, ax = plt.subplots(figsize=(8.0, 5.4))
    ax.barh(top["feature"], top["importance"], color="#147D92")
    ax.set(title="Top 15 impurity-based feature importances", xlabel="Relative importance")
    ax.grid(axis="x", alpha=0.2); fig.tight_layout()
    fig.savefig(output / "fd001_feature_importance.png", dpi=180); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7.0, 4.5))
    ax.scatter(cv_predictions["actual_rul"], cv_predictions["predicted_rul"],
               alpha=0.72, color="#147D92", edgecolor="white", linewidth=0.3)
    ax.plot([0, CAP], [0, CAP], linestyle="--", color="#D6633D", label="Ideal prediction")
    ax.set(xlim=(0, CAP), ylim=(0, CAP), xlabel="Synthetic censored RUL (cycles)",
           ylabel="Predicted RUL (cycles)", title=f"5-fold censored-engine validation: {cv_name}")
    ax.legend(frameon=False); ax.grid(alpha=0.2); fig.tight_layout()
    fig.savefig(output / "fd001_cv_scatter.png", dpi=180); plt.close(fig)


def main() -> None:
    subset = "FD001"
    output = ROOT / "reports" / "generated"
    models_dir = ROOT / "models"
    output.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    raw_train = load_train(subset)
    data = add_features(raw_train)
    columns = model_columns(data)
    cv, cv_predictions = cross_validate(data, columns)
    best_name = min(cv["metrics"], key=lambda name: cv["metrics"][name]["mae"])

    best_model = make_models()[best_name]
    best_model.fit(data[columns], data["rul"])
    raw_test, test_truth = load_test(subset)
    test_data = add_features(raw_test)
    test_last = test_data.sort_values("cycle").groupby("unit", as_index=False).tail(1).sort_values("unit")
    test_prediction = np.clip(best_model.predict(test_last[columns]), 0, CAP)
    test_predictions = pd.DataFrame({"unit": test_last["unit"].to_numpy(dtype=int),
                                     "actual_rul": test_truth,
                                     "predicted_rul": test_prediction})
    test_predictions.to_csv(output / "fd001_test_predictions.csv", index=False)
    cv_predictions[best_name].to_csv(output / "fd001_cv_predictions.csv", index=False)

    importance_values = getattr(best_model, "feature_importances_", None)
    if importance_values is None:
        # Ridge coefficients are retained as magnitudes only when it is selected.
        importance_values = np.abs(best_model.named_steps["ridge"].coef_)
        importance_type = "absolute standardized Ridge coefficient"
    else:
        importance_type = "impurity-based tree importance"
    importance = pd.DataFrame({"feature": columns, "importance": importance_values})
    importance.sort_values("importance", ascending=False).to_csv(
        output / "fd001_feature_importance.csv", index=False
    )

    result = {
        "subset": subset,
        "target_cap_cycles": CAP,
        "validation_method": "5-fold GroupKFold by engine; one deterministic synthetic censored endpoint per validation engine with RUL sampled uniformly from 0..125",
        "validation_seed": SEED,
        "validation_engines": int(data["unit"].nunique()),
        "validation": cv["metrics"],
        "validation_folds": cv["folds"],
        "selected_model": best_name,
        "test_engines": int(len(test_truth)),
        "test_target_note": "Official test RUL labels are uncapped; predictions are restricted to the training target range 0..125.",
        "test": score_predictions(test_truth, test_prediction),
        "feature_importance_type": importance_type,
    }
    (output / "metrics.json").write_text(json.dumps(result, indent=2) + "\n")
    joblib.dump({"model": best_model, "columns": columns, "subset": subset,
                 "target_cap_cycles": CAP}, models_dir / "fd001_rul.joblib")
    save_result_figures(test_predictions, importance, cv_predictions[best_name], best_name, output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
