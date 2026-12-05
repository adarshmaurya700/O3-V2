"""Compare five detectors. Thresholds are frozen on validation episodes."""

from functools import lru_cache
from threading import Lock
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    precision_recall_curve,
)

from telemetry import FEATURES, PROFILES, WINDOW, dataset, features


def rules(x):
    return np.maximum.reduce([x[:, 0] / 4.5, x[:, 4] / 9, x[:, 5] / 7, x[:, 7] / 5])


def best_threshold(truth, scores):
    precision, recall, thresholds = precision_recall_curve(truth, scores)
    f1 = (
        2
        * precision[:-1]
        * recall[:-1]
        / np.maximum(precision[:-1] + recall[:-1], 1e-12)
    )
    return float(thresholds[np.argmax(f1)])


class Detector:
    def __init__(self):
        rows, annotations = dataset("train")
        x = np.array([features(r) for r in rows])
        y = np.array([a[0] for a in annotations])
        keys = np.array([r["device"] for r in rows])

        def forest(data):
            return IsolationForest(n_estimators=55, random_state=41, n_jobs=1).fit(data)

        self.global_if = forest(x[~y])
        self.global_baseline = np.median(x[~y], axis=0)
        self.global_scale = np.maximum(
            np.quantile(x[~y], 0.8, axis=0) - np.quantile(x[~y], 0.2, axis=0),
            0.1,
        )
        self.per_device = {k: forest(x[(keys == k) & ~y]) for k in PROFILES}
        self.baseline = {k: np.median(x[(keys == k) & ~y], axis=0) for k in PROFILES}
        self.scale = {
            k: np.maximum(
                np.quantile(x[(keys == k) & ~y], 0.8, axis=0)
                - np.quantile(x[(keys == k) & ~y], 0.2, axis=0),
                0.1,
            )
            for k in PROFILES
        }
        self.rf = RandomForestClassifier(
            n_estimators=72,
            min_samples_leaf=4,
            class_weight="balanced",
            random_state=41,
            n_jobs=1,
        ).fit(x, y)
        val, ann = dataset("validation")
        scores = self.scores(val)
        self.thresholds = {
            k: best_threshold([a[0] for a in ann], v) for k, v in scores.items()
        }
        self.thresholds["rules"] = 1.0

    def scores(self, rows):
        x = np.array([features(r) for r in rows])
        keys = np.array([r["device"] for r in rows])
        per = np.zeros(len(x))
        for k in set(keys):
            mask = keys == k
            model = self.per_device.get(k, self.global_if)
            per[mask] = -model.score_samples(x[mask])
        rule = rules(x)
        votes = self.rf.predict_proba(x)[:, 1]
        # Bounded support for rule severity. Weights set before evaluation.
        return {
            "rules": rule,
            "global_if": -self.global_if.score_samples(x),
            "device_if": per,
            "random_forest": votes,
            "hybrid": 0.80 * votes + 0.12 * np.minimum(rule, 2) / 2 + 0.08 * per,
        }

    def inspect(self, row):
        scores = {k: float(v[0]) for k, v in self.scores([row]).items()}
        key = row["device"]
        x = np.array(features(row))
        baseline = self.baseline.get(key, self.global_baseline)
        scale = self.scale.get(key, self.global_scale)
        dist = abs(x - baseline) / scale
        evidence = [
            dict(
                feature=FEATURES[i],
                value=round(float(x[i]), 3),
                baseline=round(float(baseline[i]), 3),
            )
            for i in np.argsort(-dist)[:3]
        ]
        return dict(
            flag=scores["hybrid"] >= self.thresholds["hybrid"],
            score=round(scores["hybrid"], 4),
            threshold=self.thresholds["hybrid"],
            votes=sum(
                scores[k] >= t for k, t in self.thresholds.items() if k != "hybrid"
            ),
            evidence=evidence,
            scores=scores,
        )


@lru_cache(maxsize=1)
def _fit_detector():
    return Detector()


_training_lock = Lock()


def detector():
    with _training_lock:
        return _fit_detector()


def evaluate_models():
    model = detector()
    rows, annotations = dataset("test")
    y = np.array([a[0] for a in annotations])
    families = np.array([a[1] for a in annotations])
    episodes = np.array([a[2] for a in annotations])
    results = {}
    for k, scores in model.scores(rows).items():
        predicted = scores >= model.thresholds[k]
        tn, fp, fn, tp = map(
            int, confusion_matrix(y, predicted, labels=[False, True]).ravel()
        )
        delays = []
        for ep in np.unique(episodes[y]):
            hits = np.flatnonzero(predicted[episodes == ep])
            if hits.size:
                delays.append((int(hits[0]) + 1) * WINDOW)
        results[k] = dict(
            precision=tp / max(tp + fp, 1),
            recall=tp / max(tp + fn, 1),
            f1=2 * tp / max(2 * tp + fp + fn, 1),
            fpr=fp / max(fp + tn, 1),
            pr_auc_ap=float(average_precision_score(y, scores)),
            matrix=[[tn, fp], [fn, tp]],
            mean_detected_latency_s=float(np.mean(delays)) if delays else None,
            detected_episodes=len(delays),
            incident_episodes=len(set(episodes[y])),
            unseen_recall=float(predicted[families == "slow_fanout"].mean()),
            unseen_backup_fpr=float(predicted[families == "backup"].mean()),
            threshold=model.thresholds[k],
        )
    return dict(
        source="Synthetic, disjoint episodes and time blocks",
        train_windows=3600,
        validation_windows=1800,
        test_windows=len(y),
        window_seconds=WINDOW,
        models=results,
    )
