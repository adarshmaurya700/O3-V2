"""O3 Arena: reproducible, isolated synthetic challenges for the defensive SOC."""

from __future__ import annotations

import csv
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import lru_cache
import argparse
import hashlib
import io
import json
import logging
from pathlib import Path
import random
import tempfile
import threading
import time
from typing import Any
from uuid import uuid4

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import confusion_matrix

from campus import ACTIONS, RISK_LIMIT, compare, downstream, health, signature, service_safety_delta
from detection import best_threshold, detector, rules
from operations import Store, pack
from telemetry import (
    BENIGN,
    EPOCH,
    FEATURES,
    PROFILES,
    SCENARIOS,
    UNSEEN_PROFILES,
    WINDOW,
    dataset,
    features,
    observe,
)
from temporal import TemporalIncident, TemporalScenario, rollout

ARENA_VERSION = "o3-arena-1.0"
MAX_SCENARIOS = 1000
DEFAULT_QUICK_COUNT = 12
DEFAULT_COMPREHENSIVE_COUNT = 120
ARENA_JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS arena_jobs(
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    suite TEXT NOT NULL,
    seed INTEGER NOT NULL,
    count INTEGER NOT NULL,
    families TEXT NOT NULL,
    scenarios TEXT NOT NULL,
    status TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL,
    current_family TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    replayed_from TEXT,
    retry_of TEXT REFERENCES arena_jobs(id),
    result TEXT,
    error TEXT,
    worker_id TEXT NOT NULL
)
"""
ARENA_JOB_SUMMARY = """
id,suite,seed,count,families,status,progress,total,current_family,started_at,
completed_at,replayed_from,retry_of,error
"""


@dataclass(frozen=True)
class Scenario:
    id: str
    seed: int
    family: str
    description: str
    events: tuple[tuple[str, dict[str, Any]], ...]
    truth: tuple[bool, ...]
    context: dict[str, Any]
    initial_conditions: dict[str, float]
    expected: str


FAMILY_CATALOG: dict[str, dict[str, Any]] = {
    "firmware_update": dict(
        description="Benign firmware transfer with a protocol change",
        telemetry="firmware",
        truth=False,
        expected="No security incident",
    ),
    "legitimate_backup": dict(
        description="Benign archival batch with a low acknowledgement ratio",
        telemetry="backup",
        truth=False,
        expected="No security incident",
    ),
    "sudden_workload_increase": dict(
        description="Benign workload burst",
        telemetry="workload",
        truth=False,
        expected="No security incident",
    ),
    "maintenance_period": dict(
        description="Benign maintenance with retries and higher latency",
        telemetry="maintenance",
        truth=False,
        expected="No security incident",
    ),
    "temporary_device_failure": dict(
        description="Temporary simulated device impairment",
        telemetry="failures",
        truth=False,
        expected="No security incident",
    ),
    "gateway_failover": dict(
        description="Benign gateway switchover with a delayed alternate path",
        telemetry="normal",
        truth=False,
        gateways=True,
        delay=30,
        expected="No security incident",
    ),
    "normal_traffic_change": dict(
        description="Ordinary low-variance traffic",
        telemetry="normal",
        truth=False,
        expected="No security incident",
    ),
    "abnormal_traffic_volume": dict(
        description="Synthetic high-volume anomaly",
        telemetry="surge",
        truth=True,
        expected="Synthetic incident",
    ),
    "unusual_destination_count": dict(
        description="Synthetic peer fan-out anomaly",
        telemetry="unexpected",
        truth=True,
        expected="Synthetic incident",
    ),
    "repeated_connection_failures": dict(
        description="Synthetic repeated connection failures",
        telemetry="failures",
        truth=True,
        expected="Synthetic incident",
    ),
    "integrity_anomaly": dict(
        description="Synthetic heartbeat integrity anomaly",
        telemetry="integrity",
        truth=True,
        expected="Synthetic incident",
    ),
    "gradual_behavioral_drift": dict(
        description="Synthetic behaviour drifts across consecutive windows",
        telemetry="drift",
        truth=True,
        windows=4,
        expected="Synthetic incident",
    ),
    "low_intensity_anomaly": dict(
        description="Low-amplitude synthetic fan-out",
        telemetry="slow_fanout",
        truth=True,
        low_intensity=True,
        expected="Synthetic incident",
    ),
    "simultaneous_gateway_incidents": dict(
        description="Two redundant gateways show concurrent synthetic anomalies",
        telemetry="unexpected",
        truth=True,
        gateways=True,
        expected="Two concurrent synthetic incidents",
    ),
    "incorrect_dependency_assumption": dict(
        description="A hidden dependency is absent from the planner's graph",
        telemetry="unexpected",
        truth=True,
        hidden_dependency=True,
        expected="Synthetic incident with uncertain dependency",
    ),
    "ineffective_restriction": dict(
        description="A simulated restriction has reduced effectiveness",
        telemetry="unexpected",
        truth=True,
        effectiveness=0.34,
        expected="Synthetic incident with ineffective simulated control",
    ),
    "unexpected_service_degradation": dict(
        description="A service provider degrades after response selection",
        telemetry="unexpected",
        truth=True,
        future_fault=True,
        expected="Synthetic incident followed by service degradation",
    ),
    "delayed_gateway_failover": dict(
        description="A redundant path becomes available only after a long delay",
        telemetry="slow_fanout",
        truth=True,
        gateways=True,
        delay=35,
        expected="Concurrent incidents with delayed failover",
    ),
    "ambient_outage": dict(
        description="An unrelated provider starts below full capacity",
        telemetry="unexpected",
        truth=True,
        ambient=True,
        expected="Synthetic incident during an existing outage",
    ),
    "concurrent_playbook_interaction": dict(
        description="Two devices share workload and response dependencies",
        telemetry="unexpected",
        truth=True,
        concurrent=True,
        shared_load=0.74,
        expected="Two concurrent synthetic incidents",
    ),
    "stale_recovery_observation": dict(
        description="Recovery receives a replayed pre-remediation observation",
        telemetry="unexpected",
        truth=True,
        expected="Stale evidence must be rejected",
    ),
    "rollback_conflict": dict(
        description="A joint rollback must preserve leases owned by other incidents",
        telemetry="surge",
        truth=True,
        concurrent=True,
        expected="Synthetic incident with overlapping lease ownership",
    ),
}
DEMO_FAMILIES = (
    "simultaneous_gateway_incidents",
    "legitimate_backup",
    "low_intensity_anomaly",
    "incorrect_dependency_assumption",
    "ineffective_restriction",
    "ambient_outage",
    "stale_recovery_observation",
    "rollback_conflict",
)


def scenario_families() -> list[dict[str, str]]:
    return [
        {"id": name, "description": value["description"]}
        for name, value in FAMILY_CATALOG.items()
    ]


def _low_intensity(row: dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["destinations"] = min(7, max(4, int(result["destinations"] * 0.55)))
    result["connections"] = round(float(result["connections"]) * 1.12, 3)
    result["failures"] = 0
    result["heartbeat_errors"] = 0
    return result


def generate_scenarios(
    count: int,
    seed: int,
    families: list[str] | tuple[str, ...] | None = None,
) -> list[Scenario]:
    if not isinstance(count, int) or count < 1 or count > MAX_SCENARIOS:
        raise ValueError(f"Scenario count must be between 1 and {MAX_SCENARIOS}")
    selected = tuple(FAMILY_CATALOG if families is None else families)
    if not selected or any(family not in FAMILY_CATALOG for family in selected):
        raise ValueError("Unknown or empty Arena scenario family selection")
    rng = random.Random(seed)
    output: list[Scenario] = []
    campus_devices = tuple(PROFILES)
    for index in range(count):
        family = selected[index % len(selected)]
        definition = FAMILY_CATALOG[family]
        case_seed = int(seed + index * 7919 + rng.randrange(1, 100_000))
        if family == "rollback_conflict":
            devices = ("camera", "sensor")
        elif definition.get("gateways"):
            devices = ("gateway", "standby")
        elif definition.get("concurrent"):
            devices = ("camera", "sensor")
        else:
            devices = (rng.choice(campus_devices),)
        context: dict[str, Any] = {
            "workload_shock": float(definition.get("shared_load", 0.12)),
            "ambient_faults": {},
            "failover_delay_s": int(definition.get("delay", 10)),
            "response_effectiveness": float(definition.get("effectiveness", 1.0)),
            "dependency_confidence": 1.0,
        }
        conditions = {device: 1.0 for device in PROFILES}
        if definition.get("ambient"):
            fault_device = rng.choice(("camera", "air", "temp"))
            conditions[fault_device] = round(rng.uniform(0.38, 0.64), 3)
            context["ambient_faults"] = {fault_device: 0.0}
        if definition.get("future_fault"):
            fault_device = rng.choice(("camera", "gateway", "air"))
            context["ambient_faults"] = {fault_device: round(rng.uniform(0.32, 0.58), 3)}
        if definition.get("hidden_dependency"):
            context["dependency_confidence"] = round(rng.uniform(0.5, 0.75), 3)
            context["hidden_dependency"] = (
                rng.choice(tuple(("backbone", "medical_monitor", "climate"))),
                rng.choice(campus_devices),
            )
        windows = int(definition.get("windows", 1))
        events: list[tuple[str, dict[str, Any]]] = []
        truth: list[bool] = []
        for device_index, device in enumerate(devices):
            telemetry = definition["telemetry"]
            for window in range(windows):
                row = observe(
                    device,
                    telemetry,
                    index * 100 + device_index * 10 + window + 1,
                    case_seed,
                )
                if definition.get("low_intensity"):
                    row = _low_intensity(row)
                elif family == "gradual_behavioral_drift":
                    row = dict(row)
                    fraction = (window + 1) / windows
                    row["bytes_received"] = round(
                        row["bytes_received"] * (1.0 - 0.22 * fraction)
                    )
                    row["destinations"] = int(row["destinations"] + fraction * 2)
                events.append((device, row))
                truth.append(bool(definition["truth"]))
        output.append(
            Scenario(
                id=f"AR-{seed}-{index:04d}",
                seed=case_seed,
                family=family,
                description=definition["description"],
                events=tuple(events),
                truth=tuple(truth),
                context=context,
                initial_conditions=conditions,
                expected=definition["expected"],
            )
        )
    return output


def _episode_temporal_features(rows, annotations) -> np.ndarray:
    groups: dict[int, list[int]] = {}
    for index, annotation in enumerate(annotations):
        groups.setdefault(int(annotation[2]), []).append(index)
    matrix = np.zeros((len(rows), len(FEATURES) * 4 + 2), dtype=float)
    for indices in groups.values():
        indices.sort(key=lambda index: rows[index]["tick"])
        history: list[np.ndarray] = []
        rule_history: list[float] = []
        for index in indices:
            current = np.asarray(features(rows[index]), dtype=float)
            history.append(current)
            window = np.asarray(history[-5:])
            rule_value = float(rules(current.reshape(1, -1))[0])
            rule_history.append(rule_value)
            baseline = window[0]
            vector = np.concatenate(
                [
                    current,
                    np.mean(window, axis=0),
                    np.std(window, axis=0),
                    current - baseline,
                    [
                        float(np.mean(rule_history[-5:])),
                        float(sum(value >= 0.8 for value in rule_history[-5:])),
                    ],
                ]
            )
            matrix[index] = vector
    return matrix


def _metric(y, score, threshold) -> dict[str, float | int]:
    predicted = score >= threshold
    tn, fp, fn, tp = map(
        int, confusion_matrix(y, predicted, labels=[False, True]).ravel()
    )
    return {
        "windows": len(y),
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "true_negative": tn,
        "precision": tp / max(1, tp + fp),
        "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn),
        "false_positive_rate": fp / max(1, fp + tn),
    }


def _multi_seed_stream(
    seed: int, profile_set: dict[str, Any], episodes_per_family: int = 12
):
    families = (
        "normal",
        "firmware",
        "backup",
        "slow_fanout",
        "unexpected",
        "integrity",
        "maintenance",
        "workload",
    )
    rng = np.random.default_rng(seed)
    profile_keys = tuple(profile_set)
    rows: list[dict[str, Any]] = []
    annotations: list[tuple[bool, str, int]] = []
    episode_id = seed * 10_000
    for family in families:
        for _episode in range(episodes_per_family):
            key = str(rng.choice(profile_keys))
            for window in range(5):
                tick = episode_id * 5 + window
                row = observe(key, family, tick, seed)
                is_incident = family not in BENIGN + ("backup", "maintenance")
                rows.append(row)
                annotations.append((is_incident, family, episode_id))
            episode_id += 1
    return rows, annotations


@lru_cache(maxsize=1)
def fit_temporal_detector():
    """Train the research classifier and freeze its threshold on validation."""
    train_rows, train_labels = dataset("train")
    validation_rows, validation_labels = dataset("validation")
    train_x = _episode_temporal_features(train_rows, train_labels)
    validation_x = _episode_temporal_features(validation_rows, validation_labels)
    train_y = np.asarray([label[0] for label in train_labels], dtype=bool)
    validation_y = np.asarray([label[0] for label in validation_labels], dtype=bool)
    temporal_model = RandomForestClassifier(
        n_estimators=72,
        min_samples_leaf=4,
        class_weight="balanced",
        random_state=901,
        n_jobs=1,
    ).fit(train_x, train_y)
    temporal_validation_scores = temporal_model.predict_proba(validation_x)[:, 1]
    temporal_threshold = best_threshold(validation_y, temporal_validation_scores)
    return temporal_model, temporal_threshold, train_x.shape, len(validation_rows)


@lru_cache(maxsize=1)
def evaluate_detection_study() -> dict[str, Any]:
    """Compare existing detectors and a temporal RF on held-out families/seeds."""
    production = detector()
    temporal_model, temporal_threshold, train_shape, validation_windows = fit_temporal_detector()
    base_rows, base_annotations = dataset("test")
    base_y = np.asarray([label[0] for label in base_annotations], dtype=bool)
    base_family = np.asarray([label[1] for label in base_annotations])
    base_scores = production.scores(base_rows)
    all_scores = {
        **base_scores,
        "temporal_random_forest": temporal_model.predict_proba(
            _episode_temporal_features(base_rows, base_annotations)
        )[:, 1],
    }
    thresholds = {
        **production.thresholds,
        "temporal_random_forest": temporal_threshold,
    }
    holdout_metrics: dict[str, Any] = {}
    for name, scores in all_scores.items():
        threshold = thresholds[name]
        holdout_metrics[name] = {
            "all_test_families": _metric(base_y, scores, threshold),
            "slow_fanout": _metric(
                base_y[base_family == "slow_fanout"],
                scores[base_family == "slow_fanout"],
                threshold,
            ),
            "benign_backup": _metric(
                base_y[base_family == "backup"],
                scores[base_family == "backup"],
                threshold,
            ),
            "threshold": float(threshold),
        }

    per_seed: dict[int, dict[str, Any]] = {}
    seed_profile_metrics: dict[str, Any] = {}
    test_seeds = (24001, 24023, 24041, 24077, 24103)
    for seed in test_seeds:
        rows, annotations = _multi_seed_stream(seed, PROFILES)
        y = np.asarray([label[0] for label in annotations], dtype=bool)
        scores = production.scores(rows)
        augmented = temporal_model.predict_proba(
            _episode_temporal_features(rows, annotations)
        )[:, 1]
        scores["temporal_random_forest"] = augmented
        per_seed[seed] = {
            name: _metric(y, values, thresholds[name])
            for name, values in scores.items()
        }
    for seed in test_seeds:
        rows, annotations = _multi_seed_stream(seed + 500_000, UNSEEN_PROFILES, 16)
        y = np.asarray([label[0] for label in annotations], dtype=bool)
        scores = production.scores(rows)
        scores["temporal_random_forest"] = temporal_model.predict_proba(
            _episode_temporal_features(rows, annotations)
        )[:, 1]
        seed_profile_metrics[seed] = {
            name: _metric(y, values, thresholds[name])
            for name, values in scores.items()
        }

    def aggregate_seed_metrics(table):
        names = tuple(next(iter(table.values())))
        summary = {}
        for name in names:
            seed_values = [table[seed][name]["f1"] for seed in test_seeds]
            rng = np.random.default_rng(901 + len(table))
            bootstrap = [
                float(np.mean(rng.choice(seed_values, size=len(seed_values), replace=True)))
                for _ in range(1500)
            ]
            summary[name] = {
                "mean_f1_across_seeds": float(np.mean(seed_values)),
                "sd_f1_across_seeds": float(np.std(seed_values, ddof=1)),
                "seed_level_95ci": [
                    float(np.quantile(bootstrap, 0.025)),
                    float(np.quantile(bootstrap, 0.975)),
                ],
            }
        return summary

    return {
        "version": "temporal-detector-study-1.0",
        "feature_inputs": {
            "base": list(FEATURES),
            "derived": [
                "five-window rolling mean",
                "five-window rolling standard deviation",
                "current-minus-window-start trend",
                "five-window mean rule severity",
                "five-window count of rule scores at or above 0.8",
            ],
            "feature_count": train_shape[1],
            "labels_in_features": False,
        },
        "temporal_model": {
            "algorithm": "RandomForestClassifier",
            "estimators": 72,
            "min_samples_leaf": 4,
            "class_weight": "balanced",
            "random_state": 901,
            "threshold_tuned_on": "original validation episodes only",
            "threshold": float(temporal_threshold),
        },
        "split": {
            "train": {"families": "BENIGN + KNOWN", "windows": train_shape[0]},
            "validation": {"families": "BENIGN + KNOWN", "windows": validation_windows},
            "primary_test": {
                "families": ["BENIGN", "KNOWN", "slow_fanout", "backup"],
                "windows": len(base_rows),
                "unseen_families": ["slow_fanout", "backup"],
            },
            "independent_seed_tests": list(test_seeds),
            "unseen_profile_tests": list(test_seeds),
            "thresholds_used": "Frozen before all reported test streams",
        },
        "held_out_family_metrics": holdout_metrics,
        "known_profile_seed_metrics": per_seed,
        "known_profile_seed_summary": aggregate_seed_metrics(per_seed),
        "unseen_profile_seed_metrics": seed_profile_metrics,
        "unseen_profile_seed_summary": aggregate_seed_metrics(seed_profile_metrics),
        "unseen_profiles": [
            {
                "id": key,
                "category": profile.category,
                "ordinary_rate": profile.device.ordinary_rate,
                "protocol": profile.protocol,
                "telemetry_type": "synthetic evaluation-only profile",
            }
            for key, profile in UNSEEN_PROFILES.items()
        ],
        "per_device_if_unseen_behavior": (
            "Falls back to the global Isolation Forest because the held-out device "
            "has no per-device training rows."
        ),
        "production_detector_changed": False,
    }


def _scenario_json(scenario: Scenario) -> dict[str, Any]:
    return {
        "id": scenario.id,
        "seed": scenario.seed,
        "family": scenario.family,
        "description": scenario.description,
        "events": [
            {"device": device, "telemetry": row}
            for device, row in scenario.events
        ],
        "truth": list(scenario.truth),
        "context": scenario.context,
        "initial_conditions": scenario.initial_conditions,
        "expected": scenario.expected,
    }


def _scenario_from_json(data: dict[str, Any]) -> Scenario:
    scenario = Scenario(
        id=str(data["id"]),
        seed=int(data["seed"]),
        family=str(data["family"]),
        description=str(data["description"]),
        events=tuple(
            (str(row["device"]), dict(row["telemetry"]))
            for row in data["events"]
        ),
        truth=tuple(bool(value) for value in data["truth"]),
        context=dict(data["context"]),
        initial_conditions={
            str(key): float(value)
            for key, value in data["initial_conditions"].items()
        },
        expected=str(data["expected"]),
    )
    if len(scenario.events) != len(scenario.truth):
        raise ValueError("Arena replay scenario has inconsistent truth annotations")
    return scenario


def _policy_action(method: str, device: str, row: dict[str, Any]) -> str:
    channel = signature(row)
    if method == "fixed_rule":
        return {
            "volume": "rate_limit",
            "peers": "restrict",
            "retries": "restrict",
            "integrity": "isolate",
            "behaviour": "monitor",
        }[channel]
    if method == "criticality_aware":
        if PROFILES[device].device.critical:
            return "restrict" if channel != "integrity" else "partial"
        return _policy_action("fixed_rule", device, row)
    raise ValueError(f"Unknown rule response policy {method}")


def _temporal_scenario(
    scenario: Scenario,
    rows_by_device: dict[str, dict[str, Any]],
    truth_by_device: dict[str, bool],
    actions: dict[str, str],
) -> TemporalScenario:
    devices = tuple(rows_by_device)
    incidents = tuple(
        TemporalIncident(
            device=device,
            telemetry=rows_by_device[device],
            action=actions.get(device, "monitor"),
            threat_active=bool(truth_by_device.get(device, False)),
        )
        for device in devices
    )
    context = scenario.context
    return TemporalScenario(
        seed=scenario.seed,
        incidents=incidents,
        capacities=scenario.initial_conditions,
        family=scenario.family,
        workload_shock=float(context.get("workload_shock", 0.0)),
        ambient_faults={
            str(key): float(value)
            for key, value in context.get("ambient_faults", {}).items()
        },
        failover_delay_s=int(context.get("failover_delay_s", 10)),
        response_effectiveness=float(context.get("response_effectiveness", 1.0)),
        dependency_confidence=float(context.get("dependency_confidence", 1.0)),
        hidden_dependency=(
            tuple(context["hidden_dependency"])
            if context.get("hidden_dependency")
            else None
        ),
    )


def _run_rollouts(
    scenario: TemporalScenario, seeds: tuple[int, ...], verification: bool = False
) -> list[dict[str, Any]]:
    return [
        rollout(scenario, seed=seed, verification=verification) for seed in seeds
    ]


def _case_metrics(outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    if not outcomes:
        return {
            "replicates": 0,
            "contained_replicates": 0,
            "floor_violation_replicates": 0,
            "mean_weighted_availability_60s": 1.0,
            "mean_residual_risk_60s": 0.0,
            "mean_time_to_containment_s": None,
        }
    containment_times = []
    for outcome in outcomes:
        observations = outcome["observations"]
        time_to_contain = next(
            (
                item["seconds"]
                for index, item in enumerate(observations)
                if item["residual_risk"] <= RISK_LIMIT
                and all(
                    later["residual_risk"] <= RISK_LIMIT
                    for later in observations[index:]
                )
            ),
            None,
        )
        if time_to_contain is not None:
            containment_times.append(time_to_contain)
    return {
        "replicates": len(outcomes),
        "contained_replicates": sum(
            not item["summary"]["any_residual_budget_breach"] for item in outcomes
        ),
        "floor_violation_replicates": sum(
            item["summary"]["any_service_floor_breach"] for item in outcomes
        ),
        "mean_weighted_availability_60s": round(
            float(
                np.mean(
                    [
                        item["horizons"]["60"]["weighted_availability"]
                        for item in outcomes
                    ]
                )
            ),
            4,
        ),
        "mean_residual_risk_60s": round(
            float(
                np.mean(
                    [item["horizons"]["60"]["residual_risk"] for item in outcomes]
                )
            ),
            4,
        ),
        "mean_time_to_containment_s": (
            round(float(np.mean(containment_times)), 2)
            if containment_times
            else None
        ),
    }


def _planner_context(scenario: Scenario) -> dict[str, Any]:
    """Only expose runtime-estimable fields to the candidate planner."""
    # The temporal twin already accounts for each observed device's load.
    # Reusing that input as a campus-wide shock counted it nine more times.
    return {
        "failover_delay_s": int(scenario.context.get("failover_delay_s", 10)),
        "dependency_confidence": float(
            scenario.context.get("dependency_confidence", 1.0)
        ),
    }


def _evaluate_scenario(
    scenario: Scenario,
    *,
    isolated_root: Path,
    replicate_count: int = 3,
    replayed_from: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one case in its own SQLite file; never touches the live SOC DB."""
    from foresight import engine, evaluate_joint

    detector()
    engine()
    started = time.perf_counter()
    case_snapshot = _scenario_json(scenario)
    scenario_digest = hashlib.sha256(
        json.dumps(case_snapshot, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    store = Store(isolated_root / f"{uuid4().hex}.sqlite")
    with store.transaction() as db:
        run = store.current(db)
        run["conditions"] = json.dumps(scenario.initial_conditions)
        db.execute(
            "UPDATE runs SET seed=?,conditions=? WHERE id=?",
            (scenario.seed, run["conditions"], run["id"]),
        )
    detected: list[dict[str, Any]] = []
    detections: list[dict[str, Any]] = []
    latest_by_device: dict[str, dict[str, Any]] = {}
    truth_by_device: dict[str, bool] = {}
    o3_started = time.perf_counter()
    for index, ((device, row), truth) in enumerate(zip(scenario.events, scenario.truth)):
        inspection = detector().inspect(row)
        detections.append(
            {
                "index": index,
                "device": device,
                "truth": bool(truth),
                "flagged": bool(inspection["flag"]),
                "score": inspection["score"],
                "threshold": inspection["threshold"],
            }
        )
        truth_by_device[device] = truth_by_device.get(device, False) or bool(truth)
        latest_by_device[device] = row
        with store.transaction() as db:
            run = store.current(db)
            result = store.ingest(db, run, device, "arena_synthetic", row)
            if result["incident"] is not None:
                record = result["incident"]
                detected.append(record)

    # One current incident per physical device. Repeated windows update the same
    # incident; concurrent devices remain eligible for a bounded joint plan.
    incidents_by_device = {
        record["device"]: record for record in detected
    }
    o3_decision_ms = (time.perf_counter() - o3_started) * 1000
    ids = [record["id"] for record in incidents_by_device.values()]
    o3_actions = {
        device: str(record.get("selected") or "monitor")
        for device, record in incidents_by_device.items()
    }
    policy_actions: dict[str, dict[str, str]] = {}
    latencies: dict[str, float] = {}
    for method in ("fixed_rule", "criticality_aware"):
        started_policy = time.perf_counter()
        policy_actions[method] = {
            device: _policy_action(method, device, record["latest"])
            for device, record in incidents_by_device.items()
        }
        latencies[method] = (time.perf_counter() - started_policy) * 1000
    policy_actions["o3_deterministic"] = o3_actions
    latencies["o3_deterministic"] = o3_decision_ms

    foresight_plan = None
    foresight_actions: dict[str, str] = {}
    planner_ms = 0.0
    if ids:
        planner_context = _planner_context(scenario)
        started_policy = time.perf_counter()
        # Start from the same unactuated state as the comparison policies.
        # Deterministic leases produced in the ingest pass belong to that
        # comparator, not to the planner's counterfactual starting state.
        capacities = {device: scenario.initial_conditions.get(device, 1.0) for device in PROFILES}
        foresight_plan = evaluate_joint(
            list(incidents_by_device.values()),
            run_seed=scenario.seed,
            run_id=run["id"],
            tick=run["tick"],
            capacities=capacities,
            active_leases=[],
            observed_services=health(capacities),
            simulation_replicates=2,
            context=planner_context,
        )
        planner_ms = (time.perf_counter() - started_policy) * 1000
        if foresight_plan["selected"]:
            device_for_id = {
                record["id"]: record["device"]
                for record in incidents_by_device.values()
            }
            foresight_actions = {
                device_for_id[incident_id]: action
                for incident_id, action in foresight_plan["selected"]["actions"].items()
            }
    policy_actions["o3_foresight_joint"] = foresight_actions
    latencies["o3_foresight_joint"] = planner_ms

    all_devices = tuple(latest_by_device)
    base_actions = {device: "monitor" for device in all_devices}
    base_twin = _temporal_scenario(
        scenario, latest_by_device, truth_by_device, base_actions
    )
    common_seeds = tuple(
        scenario.seed + 200_003 + replicate * 137 for replicate in range(replicate_count)
    )
    baseline_outcomes = _run_rollouts(base_twin, common_seeds)
    verification_seeds = tuple(
        scenario.seed + 300_007 + replicate * 173
        for replicate in range(max(3, replicate_count))
    )
    independent_baseline = _run_rollouts(
        base_twin, verification_seeds, verification=True
    )
    baseline_floor = [
        outcome["summary"]["minimum_services"] for outcome in independent_baseline
    ]
    results: dict[str, Any] = {}
    for method, actions in policy_actions.items():
        action_map = {device: actions.get(device, "monitor") for device in all_devices}
        initial_twin = _temporal_scenario(
            scenario, latest_by_device, truth_by_device, action_map
        )
        trial = _run_rollouts(initial_twin, common_seeds)
        independent_trial = _run_rollouts(
            initial_twin, verification_seeds, verification=True
        )
        touched = {
            service
            for device in actions
            for service in downstream(device)
        }
        safety_rows = [
            service_safety_delta(before, after["summary"]["minimum_services"], touched)
            for before, after in zip(
                baseline_floor, independent_trial
            )
        ]
        risk_safe = all(
            not outcome["summary"]["any_residual_budget_breach"]
            for outcome in independent_trial
        )
        relative_safe = all(row["relative_safe"] for row in safety_rows)
        ambient_review = any(row["requires_human_review"] for row in safety_rows)
        verification_passed = risk_safe and relative_safe and not ambient_review
        applied_actions = {
            device: action for device, action in action_map.items() if action != "monitor"
        }
        rolled_back = bool(applied_actions) and not verification_passed
        effective_actions = (
            base_actions if rolled_back else action_map
        )
        effective_outcomes = (
            baseline_outcomes if rolled_back else trial
        )
        metrics = _case_metrics(effective_outcomes)
        baseline_floor_violation_replicates = sum(
            bool(outcome["summary"]["any_service_floor_breach"])
            for outcome in baseline_outcomes
        )
        response_worsened_floor = any(not row["relative_safe"] for row in safety_rows)
        prediction_disagreement = False
        prediction_service_error = None
        nominal_service_error = None
        service_errors = None
        if method == "o3_foresight_joint" and foresight_plan and foresight_plan["selected"]:
            predicted = foresight_plan["selected"]["predicted"]["60"]["services"]
            def errors(outcomes):
                return {
                    name: abs(float(values["predicted"]) - float(np.mean([
                        outcome["horizons"]["60"]["service_health"][name]
                        for outcome in outcomes
                    ])))
                    for name, values in predicted.items()
                }

            service_errors = errors(independent_trial)
            largest_error = max(service_errors.values())
            prediction_service_error = round(largest_error, 4)
            nominal_service_error = round(max(errors(trial).values()), 4)
            prediction_disagreement = largest_error > 0.15
        failure_categories = []
        if any(item["truth"] and not item["flagged"] for item in detections):
            failure_categories.append("missed_detection")
        if any(not item["truth"] and item["flagged"] for item in detections):
            failure_categories.append("false_positive")
        if not verification_passed and applied_actions:
            failure_categories.append("response_verification_failed_and_rolled_back")
        if not verification_passed and not applied_actions and incidents_by_device:
            failure_categories.append("no_action_satisfied_verification_analyst_review")
        if (
            method == "o3_foresight_joint"
            and ids
            and (not foresight_plan or foresight_plan["selected"] is None)
        ):
            failure_categories.append("no_feasible_joint_plan_analyst_review")
        if response_worsened_floor:
            failure_categories.append("response_worsened_service_floor")
        elif metrics["floor_violation_replicates"] and baseline_floor_violation_replicates:
            failure_categories.append("preexisting_service_floor_violation")
        elif metrics["floor_violation_replicates"]:
            failure_categories.append("service_floor_breach_after_policy")
        if prediction_disagreement:
            failure_categories.append("forecast_observation_disagreement")
        results[method] = {
            "selected_actions": effective_actions,
            "proposed_actions": action_map,
            "response_latency_ms": round(float(latencies[method]), 3),
            "verification": {
                "passed": verification_passed,
                "risk_budget_safe": risk_safe,
                "relative_service_safe": relative_safe,
                "requires_human_review": ambient_review,
                "rollback_performed": rolled_back,
                "rollback_restored_baseline": bool(rolled_back and effective_outcomes is baseline_outcomes),
                "verification_seeds": list(verification_seeds),
                "verification_mode": "fresh seeds with delayed failover perturbation",
                "verification_replicates": len(independent_trial),
                "baseline_floor_violation_replicates": baseline_floor_violation_replicates,
                "safety_by_replicate": safety_rows,
            },
            "human_review_required": bool(
                ambient_review
                or (not verification_passed and incidents_by_device)
                or prediction_disagreement
                or (
                    method == "o3_foresight_joint"
                    and ids
                    and (not foresight_plan or foresight_plan["selected"] is None)
                )
            ),
            "prediction_disagreement": prediction_disagreement,
            "prediction_service_error_max": prediction_service_error,
            "prediction_service_errors_by_service": (
                {name: round(error, 4) for name, error in service_errors.items()}
                if service_errors is not None else None
            ),
            "nominal_prediction_service_error_max": nominal_service_error,
            "failures": failure_categories,
            **metrics,
        }

    stale_recovery = None
    if scenario.family == "stale_recovery_observation":
        stale_recovery = _exercise_stale_recovery(store, scenario)
        if not stale_recovery["replay_rejected"]:
            results["o3_deterministic"]["failures"].append("stale_recovery_not_blocked")

    return {
        "scenario_id": scenario.id,
        "family": scenario.family,
        "description": scenario.description,
        "expected": scenario.expected,
        "seed": scenario.seed,
        "scenario_sha256": scenario_digest,
        "scenario": case_snapshot,
        "replayed_from": replayed_from,
        "detection": detections,
        "detected_incidents": len(incidents_by_device),
        "foresight": foresight_plan,
        "strategies": results,
        "stale_recovery_check": stale_recovery,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _exercise_stale_recovery(store: Store, scenario: Scenario) -> dict[str, Any]:
    """Prove a replayed pre-remediation observation cannot satisfy recovery."""
    with store.transaction() as db:
        run = store.current(db)
        device, row = scenario.events[0]
        result = store.ingest(db, run, device, "unexpected", row)
        incident = result.get("incident")
        if not incident or not incident.get("lease_active"):
            return {"replay_rejected": False, "reason": "No contained incident was raised"}
        inc_id = incident["id"]
    store.command("remediate", {"id": inc_id, "evidence": "synthetic_cleanup"})
    store.command("replay", {"id": inc_id})
    with store.transaction() as db:
        run = store.current(db)
        for _ in range(2):
            clean = observe(device, "normal", int(run["tick"]) + 1, int(run["seed"]))
            store.ingest(db, run, device, "normal", clean)
    with store.transaction() as db:
        run = store.current(db)
        current = store.get(db, run, inc_id)
        blocker = store.recovery_blocker(db, run, current)
    return {
        "incident_id": inc_id,
        "replay_rejected": bool(blocker and "non-replayed clean" in blocker),
        "recovery_blocker": blocker,
        "replay_sample_is_marked": True,
    }


def _aggregate_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    methods = ("fixed_rule", "criticality_aware", "o3_deterministic", "o3_foresight_joint")
    summary = {}
    for method in methods:
        rows = [case["strategies"][method] for case in cases]
        count = len(rows)
        actual_threats = sum(
            any(event["truth"] for event in case["detection"]) for case in cases
        )
        detected_threats = sum(
            any(event["truth"] and event["flagged"] for event in case["detection"])
            for case in cases
        )
        summary[method] = {
            "cases": count,
            "threat_cases": actual_threats,
            "detected_threat_cases": detected_threats,
            "case_detection_recall": round(detected_threats / max(1, actual_threats), 4),
            "false_positive_cases": sum(
                any(not event["truth"] and event["flagged"] for event in case["detection"])
                for case in cases
            ),
            "actions_proposed": sum(
                sum(action != "monitor" for action in row["proposed_actions"].values())
                for row in rows
            ),
            "containment_rate": round(
                sum(row["contained_replicates"] for row in rows)
                / max(1, sum(row["replicates"] for row in rows)),
                4,
            ),
            "threat_containment_rate": round(
                sum(
                    row["contained_replicates"]
                    for case, row in zip(cases, rows)
                    if any(event["truth"] for event in case["detection"])
                )
                / max(
                    1,
                    sum(
                        row["replicates"]
                        for case, row in zip(cases, rows)
                        if any(event["truth"] for event in case["detection"])
                    ),
                ),
                4,
            ),
            "mean_weighted_availability_60s": round(
                float(np.mean([row["mean_weighted_availability_60s"] for row in rows])), 4
            ) if rows else 1.0,
            "service_floor_violation_replicates": sum(
                row["floor_violation_replicates"] for row in rows
            ),
            "human_review_cases": sum(row["human_review_required"] for row in rows),
            "rollback_attempts": sum(bool(row["verification"]["rollback_performed"]) for row in rows),
            "rollback_success_rate": (
                round(
                    sum(bool(row["verification"]["rollback_restored_baseline"]) for row in rows)
                    / sum(bool(row["verification"]["rollback_performed"]) for row in rows),
                    4,
                )
                if any(row["verification"]["rollback_performed"] for row in rows)
                else None
            ),
            "mean_response_latency_ms": round(
                float(np.mean([row["response_latency_ms"] for row in rows])), 3
            ) if rows else 0.0,
            "mean_time_to_containment_s": round(
                float(np.mean([row["mean_time_to_containment_s"] for row in rows if row["mean_time_to_containment_s"] is not None])), 2
            ) if any(row["mean_time_to_containment_s"] is not None for row in rows) else None,
            "prediction_disagreement_cases": sum(row["prediction_disagreement"] for row in rows),
            "nominal_prediction_disagreement_cases": sum(
                (row["nominal_prediction_service_error_max"] or 0.0) > 0.15 for row in rows
            ),
            "failure_counts": {
                category: sum(category in row["failures"] for row in rows)
                for category in sorted({category for row in rows for category in row["failures"]})
            },
        }
    return summary


def run_suite(
    *,
    suite: str,
    seed: int,
    count: int,
    families: list[str] | tuple[str, ...] | None = None,
    progress=None,
    cancel_event: threading.Event | None = None,
    replay_scenarios: list[Scenario] | None = None,
) -> dict[str, Any]:
    if suite not in ("quick", "comprehensive", "replay"):
        raise ValueError("Unknown Arena suite")
    selected_families = tuple(
        (DEMO_FAMILIES if suite == "quick" else FAMILY_CATALOG)
        if families is None
        else families
    )
    scenarios = replay_scenarios or generate_scenarios(count, seed, selected_families)
    cases = []
    failures = []
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    warmup_started = time.perf_counter()
    detector()
    from foresight import engine

    engine()
    model_warmup_ms = round((time.perf_counter() - warmup_started) * 1000, 3)
    with tempfile.TemporaryDirectory(prefix="o3-arena-") as temporary:
        isolated_root = Path(temporary)
        for index, scenario in enumerate(scenarios):
            if cancel_event and cancel_event.is_set():
                break
            try:
                case = _evaluate_scenario(scenario, isolated_root=isolated_root)
                cases.append(case)
            except Exception as error:
                failures.append(
                    {
                        "scenario_id": scenario.id,
                        "family": scenario.family,
                        "seed": scenario.seed,
                        "category": "runner_exception",
                        "error": f"{type(error).__name__}: {error}",
                        "scenario": _scenario_json(scenario),
                    }
                )
            if progress:
                progress(index + 1, len(scenarios), scenario.family)
    detection_study = evaluate_detection_study()
    manifest = [case["scenario_sha256"] for case in cases]
    manifest_json = json.dumps(manifest, separators=(",", ":")).encode()
    return {
        "version": ARENA_VERSION,
        "suite": suite,
        "seed": int(seed),
        "started_at": started_at,
        "completed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "requested_scenarios": len(scenarios),
        "completed_scenarios": len(cases),
        "cancelled": bool(cancel_event and cancel_event.is_set()),
        "families": list(selected_families),
        "simulator": "isolated SQLite + O3 detector + synthetic temporal twin",
        "runtime_model_warmup_ms": model_warmup_ms,
        "external_network_or_device_access": False,
        "production_detector_changed": False,
        "manifest_sha256": hashlib.sha256(manifest_json).hexdigest(),
        "detection_study": detection_study,
        "response_comparison": _aggregate_cases(cases),
        "failure_count": len(failures)
        + sum(
            len(strategy["failures"])
            for case in cases
            for strategy in case["strategies"].values()
        ),
        "runner_failures": failures,
        "cases": cases,
    }


class ArenaJobs:
    """Persist Arena attempts and run their isolated evaluations on one worker."""

    def __init__(self, report_dir: Path, *, store: Store | None = None):
        self.report_dir = report_dir
        self.report_dir.mkdir(parents=True, exist_ok=True)
        self.store = store if store is not None else Store(report_dir / "jobs.sqlite")
        self.lock = threading.RLock()
        self.cancel_events: dict[str, threading.Event] = {}
        self.pending: deque[str] = deque()
        self.worker: threading.Thread | None = None
        self.worker_id = uuid4().hex
        self.closed = False
        with self.store.transaction() as db:
            db.execute(ARENA_JOB_SCHEMA)
            db.execute(
                """UPDATE arena_jobs SET status='interrupted', completed_at=?
                   WHERE status IN ('queued','running')""",
                (self.timestamp(),),
            )

    @staticmethod
    def timestamp():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def shutdown(self):
        with self.lock:
            self.closed = True
            try:
                with self.store.transaction() as db:
                    db.execute(
                        """UPDATE arena_jobs SET status='interrupted', completed_at=?
                           WHERE worker_id=? AND status IN ('queued','running')""",
                        (self.timestamp(), self.worker_id),
                    )
            finally:
                for event in self.cancel_events.values():
                    event.set()
                self.pending.clear()
                self.cancel_events.clear()

    def start(
        self,
        suite: str,
        seed: int = 2027,
        count: int | None = None,
        families: list[str] | None = None,
        replay_scenarios: list[Scenario] | None = None,
        replayed_from: str | None = None,
        retry_of: str | None = None,
    ) -> dict[str, Any]:
        if suite not in ("quick", "comprehensive", "replay"):
            raise ValueError("Suite must be quick or comprehensive")
        selected = tuple(
            (DEMO_FAMILIES if suite == "quick" else FAMILY_CATALOG)
            if families is None
            else families
        )
        scenario_count = count if count is not None else (
            DEFAULT_QUICK_COUNT if suite == "quick" else DEFAULT_COMPREHENSIVE_COUNT
        )
        scenarios = replay_scenarios or generate_scenarios(scenario_count, seed, selected)
        saved_scenarios = pack([_scenario_json(scenario) for scenario in scenarios])
        job_id = "arena-" + uuid4().hex[:12]
        with self.lock:
            if self.closed:
                raise ValueError("Arena is shutting down")
            with self.store.transaction() as db:
                db.execute(
                    """INSERT INTO arena_jobs(
                           id,suite,seed,count,families,scenarios,status,total,started_at,
                           replayed_from,retry_of,worker_id
                       ) VALUES(?,?,?,?,?,?,'queued',?,?,?,?,?)""",
                    (job_id, suite, int(seed), len(scenarios), pack(selected), saved_scenarios,
                     len(scenarios), self.timestamp(), replayed_from, retry_of, self.worker_id),
                )
            self.cancel_events[job_id] = threading.Event()
            self.pending.append(job_id)
            if self.worker is None:
                self.worker = threading.Thread(target=self._work, daemon=True, name="arena-worker")
                try:
                    self.worker.start()
                except RuntimeError as error:
                    self.pending.pop()
                    self.cancel_events.pop(job_id)
                    self.worker = None
                    self._update(job_id, status="failed", completed_at=self.timestamp(), error=str(error))
        return self.snapshot(job_id)

    def _work(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.worker = None
                    return
                job_id = self.pending.popleft()
                cancel_event = self.cancel_events[job_id]
            try:
                self._run(job_id, cancel_event)
            except Exception:
                logging.getLogger(__name__).exception("Could not persist Arena job %s", job_id)
            finally:
                with self.lock:
                    self.cancel_events.pop(job_id, None)

    def _update(self, job_id, *, previous_status=None, **changes):
        assignments = ", ".join(f"{field}=?" for field in changes)
        with self.store.transaction() as db:
            result = db.execute(
                f"""UPDATE arena_jobs SET {assignments}
                    WHERE id=? AND worker_id=? AND status IN ('queued','running')
                      AND (? IS NULL OR status=?)""",
                (*changes.values(), job_id, self.worker_id, previous_status, previous_status),
            )
            return result.rowcount == 1

    def _run(self, job_id, cancel_event):
        try:
            if cancel_event.is_set() or not self._update(job_id, previous_status="queued", status="running"):
                return
            job = self._saved_attempt(job_id)

            def update(progress, total, family):
                self._update(job_id, progress=progress, total=total, current_family=family)

            result = run_suite(
                suite=job["suite"],
                seed=job["seed"],
                count=job["count"],
                families=job["families"],
                progress=update,
                cancel_event=cancel_event,
                replay_scenarios=job["scenarios"],
            )
            saved = self._update(
                job_id,
                status="cancelled" if result["cancelled"] else "complete",
                completed_at=result["completed_at"],
                result=pack(result),
            )
        except Exception as error:
            self._update(job_id, status="failed", completed_at=self.timestamp(),
                         error=f"{type(error).__name__}: {error}")
            return
        if saved:
            self._write_report(job_id, result)

    def _write_report(self, job_id, result):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.report_dir,
                                             suffix=".tmp", delete=False) as report:
                temporary = Path(report.name)
                json.dump(result, report, indent=2)
            temporary.replace(self.report_dir / f"{job_id}.json")
        except OSError:
            logging.getLogger(__name__).exception("Could not save optional Arena report %s", job_id)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _with_families(row):
        return dict(row) | {"families": json.loads(row["families"])}

    def _saved_attempt(self, job_id):
        with self.store.transaction(write=False) as db:
            job = db.execute(
                "SELECT suite,seed,count,families,scenarios,status,replayed_from FROM arena_jobs WHERE id=?",
                (job_id,),
            ).fetchone()
        if job is None:
            raise KeyError("Arena job not found")
        return self._with_families(job) | {
            "scenarios": [_scenario_from_json(item) for item in json.loads(job["scenarios"])],
        }

    def snapshot(self, job_id: str) -> dict[str, Any]:
        return self._detail("WHERE id=?", (job_id,), "Arena job not found")

    def latest(self) -> dict[str, Any]:
        return self._detail("ORDER BY seq DESC LIMIT 1", (), "No Arena jobs have been run")

    def _detail(self, clause, args, missing):
        with self.store.transaction(write=False) as db:
            row = db.execute(f"SELECT {ARENA_JOB_SUMMARY},result FROM arena_jobs {clause}", args).fetchone()
        if row is None:
            raise KeyError(missing)
        return self._with_families(row) | {"result": json.loads(row["result"]) if row["result"] else None}

    def history(self, limit: int) -> list[dict[str, Any]]:
        with self.store.transaction(write=False) as db:
            rows = db.execute(f"SELECT {ARENA_JOB_SUMMARY} FROM arena_jobs ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        return [self._with_families(row) for row in rows]

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self.lock:
            event = self.cancel_events.get(job_id)
            if event is not None:
                event.set()
                self._update(job_id, previous_status="queued", status="cancelled", completed_at=self.timestamp())
        return self.snapshot(job_id)

    def retry(self, job_id: str) -> dict[str, Any]:
        job = self._saved_attempt(job_id)
        if job["status"] != "interrupted":
            raise ValueError("Only interrupted Arena jobs can be retried")
        return self.start(
            job["suite"], seed=job["seed"], count=job["count"], families=job["families"],
            replay_scenarios=job["scenarios"], replayed_from=job["replayed_from"], retry_of=job_id,
        )

    def replay(self, job_id: str, scenario_id: str) -> dict[str, Any]:
        try:
            job = self.snapshot(job_id)
        except KeyError as error:
            raise ValueError("Arena job has no completed scenarios to replay") from error
        report = job["result"]
        if report is None:
            raise ValueError("Arena job has no completed scenarios to replay")
        source_data = next(
            (case["scenario"] for case in report["cases"] + report["runner_failures"]
             if case["scenario_id"] == scenario_id),
            None,
        )
        if source_data is None:
            raise KeyError("Arena scenario not found in this job")
        scenario = _scenario_from_json(source_data)
        return self.start(
            "replay",
            seed=scenario.seed,
            count=1,
            families=[scenario.family],
            replay_scenarios=[scenario],
            replayed_from=f"{job_id}:{scenario_id}",
        )

    def export(self, job_id: str, format: str = "json") -> tuple[str, str]:
        job = self.snapshot(job_id)
        if not job.get("result"):
            raise ValueError("Arena report is not ready")
        if format == "json":
            return json.dumps(job["result"], indent=2), "application/json"
        if format == "csv":
            result = job["result"]
            stream = io.StringIO()
            fields = [
                "scenario_id", "family", "seed", "method", "detected_incidents",
                "actions_proposed", "contained_replicates", "floor_violation_replicates",
                "mean_weighted_availability_60s", "mean_residual_risk_60s",
                "response_latency_ms", "verification_passed", "rollback_performed",
                "prediction_disagreement", "failures",
            ]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for case in result["cases"]:
                for method, values in case["strategies"].items():
                    writer.writerow({
                        "scenario_id": case["scenario_id"],
                        "family": case["family"],
                        "seed": case["seed"],
                        "method": method,
                        "detected_incidents": case["detected_incidents"],
                        "actions_proposed": json.dumps(values["proposed_actions"], sort_keys=True),
                        "contained_replicates": values["contained_replicates"],
                        "floor_violation_replicates": values["floor_violation_replicates"],
                        "mean_weighted_availability_60s": values["mean_weighted_availability_60s"],
                        "mean_residual_risk_60s": values["mean_residual_risk_60s"],
                        "response_latency_ms": values["response_latency_ms"],
                        "verification_passed": values["verification"]["passed"],
                        "rollback_performed": values["verification"]["rollback_performed"],
                        "prediction_disagreement": values["prediction_disagreement"],
                        "failures": ";".join(values["failures"]),
                    })
            return stream.getvalue(), "text/csv"
        raise ValueError("Export format must be json or csv")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run isolated O3 synthetic Arena challenges")
    parser.add_argument("--suite", choices=("quick", "comprehensive"), default="quick")
    parser.add_argument("--seed", type=int, default=2027)
    parser.add_argument("--count", type=int)
    parser.add_argument("--family", action="append", dest="families")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    count = args.count if args.count is not None else (
        DEFAULT_QUICK_COUNT if args.suite == "quick" else DEFAULT_COMPREHENSIVE_COUNT
    )
    result = run_suite(
        suite=args.suite,
        seed=args.seed,
        count=count,
        families=args.families,
    )
    output = args.output or (
        Path(__file__).resolve().parent
        / "results"
        / f"arena_{args.suite}_{args.seed}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(output),
                "completed_scenarios": result["completed_scenarios"],
                "failure_count": result["failure_count"],
                "manifest_sha256": result["manifest_sha256"],
                "response_comparison": result["response_comparison"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
