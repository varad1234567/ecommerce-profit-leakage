"""Temporally split line-risk classifiers, validation-only thresholds, and baselines."""
from __future__ import annotations

from typing import Any
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.utils.class_weight import compute_sample_weight

from .features import FEATURE_COLUMNS

SEED = 42
CATEGORICAL_COLUMNS = ["category", "region", "customer_segment"]
NUMERIC_COLUMNS = ["quantity", "unit_price", "discount_pct", "gross_sales", "month", "is_first_order"]
TRAIN_END_EXCLUSIVE = "2025-07-01"
VALIDATION_END_EXCLUSIVE = "2025-10-01"


def _preprocessor(scale_numeric: bool) -> ColumnTransformer:
    numeric = StandardScaler() if scale_numeric else "passthrough"
    return ColumnTransformer(
        [("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL_COLUMNS),
         ("numeric", numeric, NUMERIC_COLUMNS)],
        remainder="drop", verbose_feature_names_out=False,
    )


def classifier_pipelines() -> dict[str, Pipeline]:
    lr = Pipeline([("features", _preprocessor(True)),
                   ("classifier", LogisticRegression(class_weight="balanced", max_iter=1500, random_state=SEED))])
    gbc = Pipeline([("features", _preprocessor(False)),
                    ("classifier", GradientBoostingClassifier(n_estimators=120, learning_rate=0.05,
                                                              max_depth=2, random_state=SEED))])
    return {"LogisticRegression": lr, "GradientBoostingClassifier": gbc}


def _threshold_for_f1(y_true: np.ndarray, probability: np.ndarray) -> tuple[float, float]:
    candidates = np.unique(np.concatenate(([0.0], probability.astype("float64"), [1.0])))
    best = (-1.0, -1.0)
    for threshold in candidates:
        score = float(f1_score(y_true, probability >= threshold, zero_division=0))
        candidate = (score, float(threshold))  # highest threshold breaks equal-F1 ties
        if candidate > best:
            best = candidate
    return best[1], best[0]


def _binary_metrics(y_true: np.ndarray, probability: np.ndarray, threshold: float) -> dict[str, Any]:
    predicted = (probability >= threshold).astype("int8")
    tn, fp, fn, tp = (int(x) for x in confusion_matrix(y_true, predicted, labels=[0, 1]).ravel())
    return {"precision": float(precision_score(y_true, predicted, zero_division=0)),
            "recall": float(recall_score(y_true, predicted, zero_division=0)),
            "f1": float(f1_score(y_true, predicted, zero_division=0)),
            "roc_auc": float(roc_auc_score(y_true, probability)),
            "pr_auc": float(average_precision_score(y_true, probability)),
            "confusion_matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
            "decision_threshold": float(threshold)}


def _fit(pipe: Pipeline, name: str, X: pd.DataFrame, y: np.ndarray) -> Pipeline:
    if name == "GradientBoostingClassifier":
        weights = compute_sample_weight(class_weight="balanced", y=y)
        pipe.fit(X, y, classifier__sample_weight=weights)
    else:
        pipe.fit(X, y)
    return pipe


def _feature_correlation_max_abs(pipe: Pipeline, X: pd.DataFrame, y: np.ndarray) -> tuple[float, str | None]:
    transformed = np.asarray(pipe.named_steps["features"].transform(X), dtype="float64")
    labels = y.astype("float64")
    names = list(pipe.named_steps["features"].get_feature_names_out())
    max_abs, max_name = 0.0, None
    for idx, name in enumerate(names):
        column = transformed[:, idx]
        if np.std(column) == 0:
            continue
        corr = float(np.corrcoef(column, labels)[0, 1])
        if np.isfinite(corr) and abs(corr) > max_abs:
            max_abs, max_name = abs(corr), str(name)
    return max_abs, max_name


def train_classifiers(order_lines: pd.DataFrame) -> tuple[Pipeline, dict]:
    if list(FEATURE_COLUMNS) != ["category", "region", "customer_segment", "quantity", "unit_price", "discount_pct", "gross_sales", "month", "is_first_order"]:
        raise AssertionError("FEATURE_COLUMNS changed from the canonical order-placement contract")
    X = order_lines[FEATURE_COLUMNS].copy()
    y = order_lines["is_loss_making_line"].astype("int8").to_numpy()
    dates = pd.to_datetime(order_lines["order_date"], format="%Y-%m-%d", errors="raise")
    train_mask = dates < pd.Timestamp(TRAIN_END_EXCLUSIVE)
    val_mask = (dates >= pd.Timestamp(TRAIN_END_EXCLUSIVE)) & (dates < pd.Timestamp(VALIDATION_END_EXCLUSIVE))
    test_mask = dates >= pd.Timestamp(VALIDATION_END_EXCLUSIVE)
    if not train_mask.any() or not val_mask.any() or not test_mask.any():
        raise ValueError("strict 18/3/3-month temporal split has an empty segment")
    X_train, y_train = X.loc[train_mask].reset_index(drop=True), y[train_mask.to_numpy()]
    X_val, y_val = X.loc[val_mask].reset_index(drop=True), y[val_mask.to_numpy()]
    X_test, y_test = X.loc[test_mask].reset_index(drop=True), y[test_mask.to_numpy()]
    if len(np.unique(y_train)) != 2 or len(np.unique(y_val)) != 2 or len(np.unique(y_test)) != 2:
        raise ValueError("each temporal split must contain both target classes")

    pipes, model_metrics = classifier_pipelines(), {}
    fitted: dict[str, Pipeline] = {}
    val_probabilities, thresholds = {}, {}
    for name, pipe in pipes.items():
        pipe = _fit(pipe, name, X_train, y_train)
        val_prob = pipe.predict_proba(X_val)[:, 1]
        threshold, validation_f1 = _threshold_for_f1(y_val, val_prob)
        test_prob = pipe.predict_proba(X_test)[:, 1]
        model_metrics[name] = {"validation_pr_auc": float(average_precision_score(y_val, val_prob)),
                              "validation_f1_at_selected_threshold": validation_f1,
                              "test": _binary_metrics(y_test, test_prob, threshold)}
        fitted[name], val_probabilities[name], thresholds[name] = pipe, val_prob, threshold

    winner_name = sorted(model_metrics, key=lambda n: (-model_metrics[n]["validation_pr_auc"],
                                                        -model_metrics[n]["validation_f1_at_selected_threshold"],
                                                        0 if n == "LogisticRegression" else 1))[0]
    winner = fitted[winner_name]
    winner_threshold = thresholds[winner_name]

    # Baseline 1: always predict the training majority class.
    majority = int(np.bincount(y_train, minlength=2).argmax())
    majority_probability = np.full(len(y_test), float(majority), dtype="float64")
    majority_metrics = _binary_metrics(y_test, majority_probability, 0.5)
    majority_metrics["predicted_class"] = majority

    # Baseline 2: tune a single discount-rate threshold on validation only.
    val_discount = order_lines.loc[val_mask, "discount_pct"].to_numpy(dtype="float64")
    # For a rule threshold, maximize validation F1 over validation discount rates only.
    candidates = np.unique(np.concatenate(([0.0], val_discount, [1.0000001])))
    best_rule = (-1.0, -1.0)
    for candidate in candidates:
        score = float(f1_score(y_val, val_discount >= candidate, zero_division=0))
        if (score, float(candidate)) > best_rule:
            best_rule = (score, float(candidate))
    discount_threshold, discount_validation_f1 = best_rule[1], best_rule[0]
    test_discount = order_lines.loc[test_mask, "discount_pct"].to_numpy(dtype="float64")
    discount_metrics = _binary_metrics(y_test, test_discount, discount_threshold)
    discount_metrics["discount_threshold"] = float(discount_threshold)
    discount_metrics["validation_f1"] = float(discount_validation_f1)

    # Validation-only permutation importances on the chosen model.
    importance = permutation_importance(winner, X_val, y_val, scoring="average_precision", n_repeats=3,
                                        random_state=SEED, n_jobs=-1)
    top_importance_idx = np.argsort(importance.importances_mean)[::-1][:5]
    top_importance = [{"feature": FEATURE_COLUMNS[int(i)], "mean_importance": float(importance.importances_mean[i]),
                       "std_importance": float(importance.importances_std[i])} for i in top_importance_idx]

    # Leakage diagnostic uses every transformed one-hot/numeric input in training data.
    max_correlation, max_corr_feature = _feature_correlation_max_abs(winner, X_train, y_train)
    if max_correlation > 0.99:
        raise ValueError(f"encoded feature {max_corr_feature} has target correlation {max_correlation:.6f} > 0.99")

    # Required negative control: same chosen estimator, shuffled training labels, fixed seed, untouched test.
    rng = np.random.RandomState(SEED)
    shuffled_y = y_train.copy(); rng.shuffle(shuffled_y)
    shuffled_pipe = _fit(clone(winner), winner_name, X_train, shuffled_y)
    shuffled_prob = shuffled_pipe.predict_proba(X_test)[:, 1]
    shuffled_auc = float(roc_auc_score(y_test, shuffled_prob))

    prevalence = {}
    for name, mask, labels in (("train", train_mask, y_train), ("validation", val_mask, y_val), ("test", test_mask, y_test)):
        prevalence[name] = {"rows": int(len(labels)), "loss_making_lines": int(labels.sum()),
                            "positive_prevalence": float(labels.mean())}
    result = {
        "split_dates": {"train_start": str(dates[train_mask].min().date()), "train_end_inclusive": "2025-06-30",
                        "train_end_exclusive": TRAIN_END_EXCLUSIVE, "validation_start": TRAIN_END_EXCLUSIVE,
                        "validation_end_inclusive": "2025-09-30", "validation_end_exclusive": VALIDATION_END_EXCLUSIVE,
                        "test_start": VALIDATION_END_EXCLUSIVE, "test_end_inclusive": str(dates[test_mask].max().date())},
        "class_prevalence": prevalence,
        "models": model_metrics,
        "baselines": {"majority_class": majority_metrics, "discount_threshold": discount_metrics},
        "winner": winner_name, "winner_validation_pr_auc": model_metrics[winner_name]["validation_pr_auc"],
        "winner_threshold_selected_on_validation": float(winner_threshold),
        "threshold_selection": "maximize validation F1; highest threshold breaks ties",
        "model_selection": "highest validation PR-AUC; validation F1 tie-break; LogisticRegression final tie-break",
        "permutation_importance": {"split": "validation", "scoring": "average_precision", "top_5": top_importance},
        "shuffled_label_test_roc_auc": shuffled_auc,
        "feature_target_correlation_max_abs": float(max_correlation), "max_correlated_feature": max_corr_feature,
    }
    return winner, result
