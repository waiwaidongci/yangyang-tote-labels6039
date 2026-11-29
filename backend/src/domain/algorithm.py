"""Use boosted decision stumps to prioritize poor barcode labels."""
import numpy as np
from sklearn.ensemble import AdaBoostClassifier
from sklearn.metrics import f1_score
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier

from src.domain.numeric import binary_labels, matrix, number


FIELDS = ["contrast", "wrinkle_pct", "scan_ms", "print_age"]


def evaluate(rows, params):
    data = matrix(rows, FIELDS)
    labels = binary_labels(rows, "relabel")
    train, test = train_test_split(np.arange(len(rows)), test_size=0.25, stratify=labels, random_state=22)
    model = AdaBoostClassifier(
        estimator=DecisionTreeClassifier(max_depth=1, min_samples_leaf=3),
        n_estimators=params.rounds, learning_rate=0.7, random_state=9,
    ).fit(data[train], labels[train])
    scores = model.predict_proba(data[test])[:, 1]
    prediction = model.predict(data[test])
    stage_scores = [f1_score(labels[test], stage, zero_division=0) for stage in model.staged_predict(data[test])]
    active = len(model.estimators_)
    return {
        "metrics": {"holdout_f1": number(f1_score(labels[test], prediction, zero_division=0)), "active_rounds": active},
        "diagnostics": {"estimator_weights": list(map(number, model.estimator_weights_[:active])),
                        "holdout_f1_by_round": list(map(number, stage_scores))},
        "records": [
            {"id": rows[idx]["id"], "reprint_probability": number(score), "requested_reprint": int(labels[idx]),
             "recommendation": "reprint" if flag else "keep", "review": bool(flag or labels[idx] != flag)}
            for idx, score, flag in zip(test, scores, prediction)
        ],
    }
