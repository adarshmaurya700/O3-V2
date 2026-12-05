"""Foresight temporal prediction and bounded coordinated response planning."""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import itertools
import math
import random
import time
from typing import Any

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

from campus import ACTIONS, ESTIMATES, RISK_LIMIT, SERVICES, demands, downstream, health, service_safety_delta
from telemetry import PROFILES, features, observe
from temporal import HORIZONS, SERVICE_NAMES, TemporalIncident, TemporalScenario, capacity_state, initial_services, rollout

MODEL_VERSION = "o3-foresight-rf-1.0"
TRAIN_SEED = 731
TRAIN_FAMILIES = (
    "workload_surge",
    "routine_backup",
    "behavior_drift",
    "temporary_failure",
    "routine_failover",
    "slow_fanout",
)
VALIDATION_FAMILIES = ("firmware_maintenance", "low_intensity_activity")
TEST_FAMILIES = (
    "hidden_dependency",
    "delayed_failover",
    "ineffective_restriction",
    "ambient_outage",
    "shared_contention",
    "concurrent_incidents",
)
TEST_SEEDS = (9901, 9917, 9941, 9973, 10007)
CALIBRATION_SEEDS = (18101, 18143, 18169, 18217, 18253)
INDEPENDENT_TEST_SEEDS = (31013, 31033, 31051, 31069, 31091, 31121)
INTERVAL_VERSION = "o3-service-interval-2.0"
INTERVAL_COVERAGE = 0.90
STRESS_EPISODES = 8

# Calibration includes single stressors and combinations. The independently
# seeded challenge suite uses separate, fixed compound-stress profiles.
CALIBRATION_PROFILES = {
    "ordinary_operations": dict(load=(0.0, 0.20)),
    "load_variation": dict(load=(0.15, 0.95), peers=2),
    "local_outage": dict(load=(0.04, 0.42), fault=True),
    "redundant_path_failure": dict(load=(0.04, 0.42), gateways=True),
    "incomplete_dependencies": dict(load=(0.05, 0.42), hidden=True),
    "compound_environment": dict(load=(0.18, 0.95), peers=3, fault=True, hidden=True),
}
INDEPENDENT_TEST_PROFILES = {
    "backup_overlap": dict(load=(0.12, 0.46), peers=2, benign=True),
    "capacity_loss_at_peak": dict(load=(0.50, 0.85), peers=2, fault=True),
    "redundant_path_under_load": dict(load=(0.10, 0.55), gateways=True, fault=True),
    "delayed_alternate_with_weak_control": dict(
        load=(0.10, 0.37), gateways=True, weak_control=True
    ),
    "uncertain_provider_with_workload": dict(load=(0.15, 0.57), hidden=True, fault=True),
    "three_overlapping_controls": dict(load=(0.15, 0.68), peers=3, hidden=True),
}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, float(value)))


def _scenario(
    seed: int, family: str, index: int, *, actions: tuple[str, ...] | None = None
) -> TemporalScenario:
    rng = random.Random(seed * 1009 + index * 97 + sum(map(ord, family)))
    common = {
        "workload_surge": dict(telemetry="surge", workload=0.12, delay=7),
        "routine_backup": dict(telemetry="backup", workload=0.38, delay=12),
        "behavior_drift": dict(telemetry="drift", workload=0.10, delay=10),
        "temporary_failure": dict(telemetry="failures", workload=0.10, delay=14),
        "routine_failover": dict(telemetry="unexpected", workload=0.13, delay=9),
        "slow_fanout": dict(telemetry="slow_fanout", workload=0.08, delay=13),
        "firmware_maintenance": dict(telemetry="firmware", workload=0.46, delay=13),
        "low_intensity_activity": dict(telemetry="slow_fanout", workload=0.04, delay=11),
        "hidden_dependency": dict(telemetry="unexpected", workload=0.16, delay=11),
        "delayed_failover": dict(telemetry="unexpected", workload=0.18, delay=34),
        "ineffective_restriction": dict(telemetry="unexpected", workload=0.17, delay=18),
        "ambient_outage": dict(telemetry="workload", workload=0.19, delay=16),
        "shared_contention": dict(telemetry="workload", workload=0.78, delay=22),
        "concurrent_incidents": dict(telemetry="slow_fanout", workload=0.23, delay=16),
    }.get(family)
    if common is None:
        raise ValueError(f"Unknown Foresight scenario family {family}")

    if family == "concurrent_incidents":
        devices = ("gateway", "standby")
    else:
        devices = (rng.choice(tuple(PROFILES)),)
    if actions is None:
        actions = tuple(rng.choice(ACTIONS) for _ in devices)
    if len(actions) != len(devices):
        raise ValueError("One action is required for each simulated incident")

    incidents = tuple(
        TemporalIncident(
            device=device,
            telemetry=observe(device, common["telemetry"], index * 4 + offset, seed),
            action=action,
            threat_active=family
            not in {
                "routine_backup",
                "temporary_failure",
                "firmware_maintenance",
            },
        )
        for offset, (device, action) in enumerate(zip(devices, actions))
    )
    capacities = {device: round(rng.uniform(0.82, 1.0), 3) for device in PROFILES}
    leases: tuple[tuple[str, str], ...] = ()
    if rng.random() < 0.22:
        other = rng.choice(tuple(PROFILES))
        if other not in devices:
            leases = ((other, rng.choice(("restrict", "rate_limit"))),)

    faults: dict[str, float] = {}
    hidden: tuple[str, str] | None = None
    confidence = round(rng.uniform(0.86, 1.0), 3)
    effectiveness = rng.uniform(0.76, 1.08)
    if family == "temporary_failure":
        faults[rng.choice(devices)] = rng.uniform(0.16, 0.48)
    elif family == "delayed_failover":
        faults["gateway"] = rng.uniform(0.12, 0.35)
    elif family == "ineffective_restriction":
        effectiveness = rng.uniform(0.28, 0.52)
    elif family == "ambient_outage":
        faults[rng.choice(("camera", "gateway", "air", "temp"))] = rng.uniform(
            0.35, 0.72
        )
    elif family == "hidden_dependency":
        service = rng.choice(tuple(SERVICES))
        provider = rng.choice(tuple(PROFILES))
        hidden = (service, provider)
        capacities[provider] = rng.uniform(0.32, 0.64)
        confidence = rng.uniform(0.54, 0.78)
    elif family == "shared_contention":
        capacities[rng.choice(tuple(PROFILES))] = rng.uniform(0.62, 0.81)

    scenario = TemporalScenario(
        seed=seed,
        incidents=incidents,
        capacities=capacities,
        active_leases=leases,
        family=family,
        workload_shock=float(common["workload"] * rng.uniform(0.75, 1.25)),
        ambient_faults=faults,
        failover_delay_s=int(common["delay"]),
        response_effectiveness=float(effectiveness),
        dependency_confidence=float(confidence),
        hidden_dependency=hidden,
    )
    current = initial_services(scenario)
    history = tuple(
        {
            name: _clamp(current[name] + rng.gauss(0.0, 0.018))
            for name in SERVICE_NAMES
        }
        for _ in (3, 2, 1)
    )
    return replace(scenario, observed_services=current, service_history=history)


def _stress_scenario(seed: int, family: str, index: int) -> TemporalScenario:
    """Deterministic challenge inputs; latent dynamics stay outside the encoder."""
    profile = (CALIBRATION_PROFILES | INDEPENDENT_TEST_PROFILES)[family]
    rng = random.Random(seed * 1013 + index * 103)
    gateways = ("gateway", "standby")
    devices = (
        gateways if profile.get("gateways")
        else rng.sample(tuple(PROFILES), rng.randint(1, profile.get("peers", 1)))
    )
    incident_families = ("unexpected", "slow_fanout", "integrity", "drift", "surge")
    benign_families = ("normal", "backup", "workload", "firmware")
    incidents = []
    for offset, device in enumerate(devices):
        benign = profile.get("benign", False) or rng.random() < 0.15
        telemetry_family = rng.choice(benign_families if benign else incident_families)
        incidents.append(
            TemporalIncident(
                device=device,
                telemetry=observe(device, telemetry_family, index * 4 + offset, seed),
                action=rng.choice(ACTIONS),
                threat_active=not benign,
            )
        )

    capacities = {device: rng.uniform(0.84, 1.0) for device in PROFILES}
    if profile.get("gateways"):
        capacities[rng.choice(gateways)] = rng.uniform(0.0, 0.32)
    faults = (
        {rng.choice(tuple(PROFILES)): rng.uniform(0.25, 0.78)}
        if profile.get("fault")
        else {}
    )
    hidden = None
    confidence = rng.uniform(0.82, 1)
    if profile.get("hidden"):
        provider = rng.choice(tuple(PROFILES))
        hidden = (rng.choice(SERVICE_NAMES), provider)
        capacities[provider] = rng.uniform(0.28, 0.68)
        confidence = rng.uniform(0.48, 0.8)
    other_devices = sorted(set(PROFILES) - set(devices))
    leases = (
        ((rng.choice(other_devices), rng.choice(("restrict", "rate_limit"))),)
        if other_devices and rng.random() < 0.35
        else ()
    )
    scenario = TemporalScenario(
        seed=seed,
        incidents=tuple(incidents),
        capacities=capacities,
        active_leases=leases,
        family=family,
        workload_shock=rng.uniform(*profile["load"]),
        ambient_faults=faults,
        failover_delay_s=rng.randint(18, 42) if profile.get("gateways") else rng.randint(5, 20),
        response_effectiveness=(
            rng.uniform(0.28, 0.60) if profile.get("weak_control") else rng.uniform(0.72, 1.05)
        ),
        dependency_confidence=confidence,
        hidden_dependency=hidden,
    )
    current = initial_services(scenario)
    history = tuple(
        {name: _clamp(value + rng.gauss(0.0, 0.020)) for name, value in current.items()}
        for _ in range(3)
    )
    return replace(scenario, observed_services=current, service_history=history)


def _feature_names() -> tuple[str, ...]:
    names = [
        "horizon_seconds",
        "incident_count",
        "active_lease_count",
        "dependency_confidence",
        "failover_delay_seconds",
        "capacity_mean",
        "capacity_min",
        "shared_load_estimate",
    ]
    for service in SERVICE_NAMES:
        names.extend((f"service:{service}", f"service_trend:{service}"))
    for slot in range(3):
        names.extend(
            [f"incident{slot}:present", f"incident{slot}:critical", f"incident{slot}:depth"]
        )
        names.extend(
            f"incident{slot}:telemetry:{name}"
            for name in (
                "volume_ratio", "packet_size_ratio", "receive_ratio", "connections",
                "destinations", "failures", "latency_ms", "heartbeat_errors",
                "availability", "protocol_changed",
            )
        )
        names.extend(
            f"incident{slot}:demand:{name}"
            for name in ("volume", "peers", "retries", "integrity")
        )
        names.extend(f"incident{slot}:action:{action}" for action in ACTIONS)
        names.append(f"incident{slot}:device_capacity")
    return tuple(names)


FEATURE_NAMES = _feature_names()
TARGET_NAMES = (*SERVICE_NAMES, "residual_risk")


def input_features(scenario: TemporalScenario, horizon: int) -> list[float]:
    """Build inference-only features; never reads family, seed or future labels."""
    if horizon not in HORIZONS:
        raise ValueError("Foresight horizon must be one of 15, 30 or 60 seconds")
    capacities = capacity_state(scenario)
    services = initial_services(scenario)
    values = [
        float(horizon),
        float(min(3, len(scenario.incidents))),
        float(len(scenario.active_leases)),
        _clamp(scenario.dependency_confidence),
        min(60.0, max(0.0, float(scenario.failover_delay_s))),
        float(np.mean(list(capacities.values()))),
        float(min(capacities.values())),
        float(
            np.mean(
                [
                    max(0.0, features(item.telemetry)[0] - 1.0)
                    for item in scenario.incidents
                ]
                or [0.0]
            )
        ),
    ]
    previous = scenario.service_history[-1] if scenario.service_history else services
    oldest = scenario.service_history[0] if scenario.service_history else previous
    for service in SERVICE_NAMES:
        values.extend(
            [
                services[service],
                (float(previous.get(service, services[service]))
                 - float(oldest.get(service, services[service])))
                / max(1, len(scenario.service_history) - 1),
            ]
        )
    for slot in range(3):
        incident = scenario.incidents[slot] if slot < len(scenario.incidents) else None
        if incident is None:
            values.extend([0.0] * (3 + 10 + 4 + len(ACTIONS) + 1))
            continue
        profile = PROFILES[incident.device]
        vector = [float(v) for v in features(incident.telemetry)]
        channel_demand = [float(v) for v in demands(incident.telemetry)]
        controls = [
            action for device, action in scenario.active_leases if device == incident.device
        ]
        controls.append(incident.action)
        values.extend(
            [
                1.0,
                float(profile.device.critical),
                float(len(downstream(incident.device))),
                *vector,
                *channel_demand,
                *[float(action in controls) for action in ACTIONS],
                capacities[incident.device],
            ]
        )
    if len(values) != len(FEATURE_NAMES):
        raise RuntimeError("Foresight feature schema and encoder differ")
    return values


def _target(rollout_result: dict[str, Any], horizon: int) -> list[float]:
    point = rollout_result["horizons"][str(horizon)]
    return [float(point["service_health"][service]) for service in SERVICE_NAMES] + [
        float(point["residual_risk"])
    ]


def _make_examples(
    families: tuple[str, ...],
    seeds: tuple[int, ...],
    episodes_per_family: int,
    *,
    generator=_scenario,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]]]:
    vectors: list[list[float]] = []
    labels: list[list[float]] = []
    metadata: list[dict[str, Any]] = []
    index = 0
    for seed in seeds:
        for family in families:
            for episode in range(episodes_per_family):
                episode_seed = seed + episode * 131 + sum(map(ord, family))
                scenario = generator(episode_seed, family, index)
                outcome = rollout(scenario)
                for horizon in HORIZONS:
                    vectors.append(input_features(scenario, horizon))
                    labels.append(_target(outcome, horizon))
                    metadata.append(
                        {
                            "family": family,
                            "seed": seed,
                            "episode_seed": episode_seed,
                            "episode": index,
                            "horizon": horizon,
                            "scenario": scenario,
                            "observed": outcome,
                        }
                    )
                index += 1
    return np.asarray(vectors, dtype=float), np.asarray(labels, dtype=float), metadata


def deterministic_prediction(scenario: TemporalScenario, horizon: int) -> list[float]:
    del horizon
    capacity = capacity_state(scenario)
    actions: dict[str, list[str]] = {device: [] for device in PROFILES}
    for device, action in scenario.active_leases:
        if device in actions and action in ESTIMATES:
            actions[device].append(action)
    for incident in scenario.incidents:
        actions[incident.device].append(incident.action)
    risk = 0.0
    for incident in scenario.incidents:
        vector = demands(incident.telemetry)
        controls = actions[incident.device] or ["monitor"]
        risk = max(
            risk,
            *(
                value * min(ESTIMATES[action][index] for action in controls)
                for index, value in enumerate(vector)
            ),
        )
    for device, controls in actions.items():
        if controls:
            capacity[device] *= min(ESTIMATES[action][4] for action in controls)
    service = health(capacity)
    return [service[name] for name in SERVICE_NAMES] + [float(risk)]


def persistence_prediction(scenario: TemporalScenario, horizon: int) -> list[float]:
    del horizon
    services = initial_services(scenario)
    risk = max(
        (max(demands(item.telemetry), default=0.0) for item in scenario.incidents),
        default=0.0,
    )
    return [services[name] for name in SERVICE_NAMES] + [float(risk)]


def temporal_heuristic_prediction(
    scenario: TemporalScenario, horizon: int
) -> list[float]:
    services = initial_services(scenario)
    history = scenario.service_history
    older = history[0] if history else services
    newer = history[-1] if history else services
    divisor = max(1, len(history) - 1)
    result = [
        _clamp(
            services[name]
            + (newer.get(name, services[name]) - older.get(name, services[name]))
            / divisor
            * (horizon / 5.0)
            * 0.45
        )
        for name in SERVICE_NAMES
    ]
    risk = deterministic_prediction(scenario, horizon)[-1]
    result.append(_clamp(risk * (1.0 + 0.0025 * horizon), 0.0, 20.0))
    return result


def _predict_metric(
    truth: np.ndarray, predicted: np.ndarray, metadata: list[dict[str, Any]]
) -> dict[str, Any]:
    service_truth = truth[:, : len(SERVICE_NAMES)]
    service_prediction = predicted[:, : len(SERVICE_NAMES)]
    absolute = np.abs(service_prediction - service_truth)
    floors = np.asarray([SERVICES[name][1] for name in SERVICE_NAMES])
    real_breach = service_truth < floors
    forecast_breach = service_prediction < floors
    true_positive = int(np.logical_and(real_breach, forecast_breach).sum())
    precision = true_positive / max(1, int(forecast_breach.sum()))
    recall = true_positive / max(1, int(real_breach.sum()))
    episode_errors: dict[int, list[float]] = {}
    for index, item in enumerate(metadata):
        episode_errors.setdefault(int(item["episode"]), []).extend(absolute[index].tolist())
    per_episode = np.asarray(
        [float(np.mean(values)) for values in episode_errors.values()], dtype=float
    )
    rng = np.random.default_rng(TRAIN_SEED + len(metadata))
    samples = np.asarray(
        [
            float(np.mean(rng.choice(per_episode, size=len(per_episode), replace=True)))
            for _ in range(500)
        ]
    )
    actual_times: list[int] = []
    time_errors: list[int] = []
    for episode in sorted(episode_errors):
        rows = [item for item in metadata if item["episode"] == episode]
        if not rows:
            continue
        observed = rows[0]["observed"]["observations"]
        actual_breach = next(
            (
                point["seconds"]
                for point in observed
                if any(
                    point["service_health"][name] < SERVICES[name][1]
                    for name in SERVICE_NAMES
                    if SERVICES[name][1] > 0
                )
            ),
            None,
        )
        if actual_breach is None:
            continue
        actual_times.append(actual_breach)
        predicted_time = None
        points = sorted(
            (item for item in rows if item.get("prediction") is not None),
            key=lambda item: item["horizon"],
        )
        for item in points:
            if any(
                item["prediction"][index] < SERVICES[name][1]
                for index, name in enumerate(SERVICE_NAMES)
                if SERVICES[name][1] > 0
            ):
                predicted_time = item["horizon"]
                break
        time_errors.append(
            abs(actual_breach - predicted_time)
            if predicted_time is not None
            else 75
        )
    return {
        "service_mae": float(mean_absolute_error(service_truth, service_prediction)),
        "service_rmse": float(np.sqrt(mean_squared_error(service_truth, service_prediction))),
        "residual_risk_mae": float(mean_absolute_error(truth[:, -1], predicted[:, -1])),
        "breach_precision": precision,
        "breach_recall": recall,
        "breach_true_positive": true_positive,
        "breach_predicted": int(forecast_breach.sum()),
        "breach_actual": int(real_breach.sum()),
        "time_to_degradation_mae_seconds": (
            float(np.mean(time_errors)) if time_errors else None
        ),
        "time_to_degradation_cases": len(actual_times),
        "trajectory_mae_95ci": [
            float(np.quantile(samples, 0.025)),
            float(np.quantile(samples, 0.975)),
        ],
        "trajectories": len(episode_errors),
    }


POINT_METHODS = {
    "deterministic_dependency": deterministic_prediction,
    "persistence": persistence_prediction,
    "temporal_heuristic": temporal_heuristic_prediction,
}


def _predictions_for(
    model: RandomForestRegressor, features: np.ndarray, metadata: list[dict[str, Any]]
) -> dict[str, np.ndarray]:
    return {
        **{
            name: np.asarray([method(item["scenario"], item["horizon"]) for item in metadata])
            for name, method in POINT_METHODS.items()
        },
        "learned_random_forest": model.predict(features),
    }


def _interval_offsets(
    residuals: np.ndarray, metadata: list[dict[str, Any]]
) -> dict[int, np.ndarray]:
    """Fit signed lower/upper residual bounds separately at each horizon."""
    offsets = {}
    tail = (1.0 - INTERVAL_COVERAGE) / 2
    for horizon in HORIZONS:
        rows = np.asarray([item["horizon"] == horizon for item in metadata])
        ordered = np.sort(residuals[rows], axis=0)
        count = len(ordered)
        lower = math.floor((count + 1) * tail)
        upper = math.ceil((count + 1) * (1.0 - tail))
        if not 1 <= lower <= upper <= count:
            raise ValueError("The calibration set has too few independent trajectories")
        # Keep the point estimate inside the interval even for strongly biased tails.
        offsets[horizon] = np.stack(
            [np.minimum(ordered[lower - 1], 0), np.maximum(ordered[upper - 1], 0)]
        )
    return offsets


def _bounds(points: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    """Apply offsets and respect physical support for both target types."""
    limits = np.maximum(points[:, None, :] + offsets, 0)
    limits[:, :, : len(SERVICE_NAMES)] = np.minimum(limits[:, :, : len(SERVICE_NAMES)], 1)
    return limits


def _service_interval_metrics(
    truth: np.ndarray, bounds: np.ndarray, metadata: list[dict[str, Any]]
) -> dict[str, Any]:
    lower = bounds[:, 0, : len(SERVICE_NAMES)]
    upper = bounds[:, 1, : len(SERVICE_NAMES)]
    observed = truth[:, : len(SERVICE_NAMES)]
    below, above = observed < lower, observed > upper
    hit = ~(below | above)
    width = upper - lower

    def stats(rows, columns=slice(None)):
        return {
            "service_values": int(hit[rows, columns].size),
            "coverage": float(np.mean(hit[rows, columns])),
            "mean_width": float(np.mean(width[rows, columns])),
            "below_lower": int(np.sum(below[rows, columns])),
            "above_upper": int(np.sum(above[rows, columns])),
        }

    families = list(dict.fromkeys(item["family"] for item in metadata))
    return {
        **stats(slice(None)),
        "by_horizon": {
            str(horizon): stats([item["horizon"] == horizon for item in metadata])
            for horizon in HORIZONS
        },
        "by_family": {
            family: stats([item["family"] == family for item in metadata])
            for family in families
        },
        "by_service": {
            name: stats(slice(None), index) for index, name in enumerate(SERVICE_NAMES)
        },
        "simultaneous_trajectory_coverage": float(
            np.mean(hit.reshape(-1, len(HORIZONS) * len(SERVICE_NAMES)).all(axis=1))
        ),
    }


def _evaluate_test(
    state: dict[str, Any],
    families: tuple[str, ...],
    seeds: tuple[int, ...],
    episodes: int,
    *,
    generator=_scenario,
) -> dict[str, Any]:
    x_test, y_test, test_meta = _make_examples(families, seeds, episodes, generator=generator)
    test_predictions = _predictions_for(state["model"], x_test, test_meta)
    results_by_method = {}
    test_seed_rows: dict[int, dict[str, Any]] = {}
    seed_indices = {
        seed: [i for i, item in enumerate(test_meta) if item["seed"] == seed] for seed in seeds
    }
    for name, values in test_predictions.items():
        for item, prediction in zip(test_meta, values):
            item["prediction"] = prediction.tolist()
        results_by_method[name] = _predict_metric(y_test, values, test_meta)
        for seed, indices in seed_indices.items():
            test_seed_rows.setdefault(seed, {})[name] = _predict_metric(
                y_test[indices], values[indices], [test_meta[i] for i in indices]
            )

    legacy_bounds = _bounds(test_predictions["learned_random_forest"], state["legacy_offsets"])
    offsets = np.stack([state["interval_offsets"][item["horizon"]] for item in test_meta])
    revised_bounds = _bounds(test_predictions[state["selected_method"]], offsets)
    interval_comparison = {
        "legacy": _service_interval_metrics(y_test, legacy_bounds, test_meta),
        "revised": _service_interval_metrics(y_test, revised_bounds, test_meta),
    }
    return {
        "families": list(families),
        "seeds": list(seeds),
        "trajectories": len(test_meta) // len(HORIZONS),
        "feature_rows": len(x_test),
        "metrics_by_method": results_by_method,
        "per_seed": test_seed_rows,
        "learned_90_interval_service_coverage": interval_comparison["revised"]["coverage"],
        "learned_90_interval_nominal_coverage": INTERVAL_COVERAGE,
        "service_interval_comparison": interval_comparison,
    }


def _train() -> dict[str, Any]:
    x_train, y_train, train_meta = _make_examples(
        TRAIN_FAMILIES, (5101, 5113, 5147), 8
    )
    x_validation, y_validation, validation_meta = _make_examples(
        VALIDATION_FAMILIES, (7207, 7219), 8
    )
    model = RandomForestRegressor(
        n_estimators=72,
        min_samples_leaf=3,
        max_features=0.9,
        n_jobs=1,
        random_state=TRAIN_SEED,
    ).fit(x_train, y_train)
    val_predictions = _predictions_for(model, x_validation, validation_meta)
    validation_scores = {
        name: float(
            np.sqrt(
                mean_squared_error(
                    y_validation[:, : len(SERVICE_NAMES)],
                    values[:, : len(SERVICE_NAMES)],
                )
            )
        )
        for name, values in val_predictions.items()
    }
    selected_method = min(validation_scores, key=validation_scores.get)
    legacy_q90 = np.quantile(
        np.abs(y_validation - val_predictions["learned_random_forest"]),
        INTERVAL_COVERAGE,
        axis=0,
    )
    x_calibration, y_calibration, calibration_meta = _make_examples(
        tuple(CALIBRATION_PROFILES), CALIBRATION_SEEDS, STRESS_EPISODES,
        generator=_stress_scenario,
    )
    calibration_points = _predictions_for(model, x_calibration, calibration_meta)[selected_method]
    offsets = _interval_offsets(y_calibration - calibration_points, calibration_meta)
    state = {
        "model_version": MODEL_VERSION,
        "model": model,
        "selected_method": selected_method,
        "feature_names": FEATURE_NAMES,
        "target_names": TARGET_NAMES,
        "legacy_offsets": np.stack([-legacy_q90, legacy_q90]),
        "interval_offsets": offsets,
        "calibration": {
            "version": INTERVAL_VERSION,
            "families": list(CALIBRATION_PROFILES),
            "seeds": list(CALIBRATION_SEEDS),
            "trajectories": len(calibration_meta) // len(HORIZONS),
            "feature_rows": len(x_calibration),
            "nominal_coverage": INTERVAL_COVERAGE,
            "offsets_by_horizon": {str(h): values.tolist() for h, values in offsets.items()},
        },
        "validation": {
            "families": list(VALIDATION_FAMILIES),
            "seeds": [7207, 7219],
            "service_rmse_by_method": validation_scores,
        },
        "evaluation": {
            "train": {
                "families": list(TRAIN_FAMILIES),
                "seeds": [5101, 5113, 5147],
                "trajectories": len(train_meta) // len(HORIZONS),
                "feature_rows": len(x_train),
            },
            "validation": {
                "trajectories": len(validation_meta) // len(HORIZONS),
                "feature_rows": len(x_validation),
            },
        },
    }
    return state


@lru_cache(maxsize=1)
def _fitted_state() -> dict[str, Any]:
    """Fit and calibrate once per process without opening a test split."""
    return _train()


@lru_cache(maxsize=1)
def _original_test() -> dict[str, Any]:
    return _evaluate_test(_fitted_state(), TEST_FAMILIES, TEST_SEEDS, 6)


def engine() -> dict[str, Any]:
    """Warm the model and the original coverage shown by the existing API."""
    state = _fitted_state()
    _original_test()
    return state


def _public_metrics() -> dict[str, Any]:
    state = engine()
    evaluation = state["evaluation"]
    return {
        "model_version": state["model_version"],
        "selected_method": state["selected_method"],
        "feature_count": len(state["feature_names"]),
        "input_features": list(state["feature_names"]),
        "targets": list(state["target_names"]),
        "horizons_seconds": list(HORIZONS),
        "train": evaluation["train"],
        "validation": {
            **state["validation"],
            "selection_rule": "Lowest service RMSE on held-out validation families",
        },
        "test": _original_test(),
        "interval_method": "Asymmetric order-statistic residual intervals by horizon and target",
        "interval_calibration": state["calibration"],
        "residual_risk_forecast_advisory_only": True,
        "test_data_used_for_selection": False,
    }


def predict(scenario: TemporalScenario) -> dict[str, Any]:
    return predict_many([scenario])[0]


def predict_many(scenarios: list[TemporalScenario]) -> list[dict[str, Any]]:
    """Batch all horizon rows in one forest call without changing response fields."""
    if not scenarios:
        return []
    state = engine()
    vectors = np.asarray(
        [input_features(scenario, horizon) for scenario in scenarios for horizon in HORIZONS],
        dtype=float,
    )
    learned = state["model"].predict(vectors).reshape(len(scenarios), len(HORIZONS), -1)
    uncertainty = {
        "type": "90% horizon-specific signed residual interval from validation",
        "version": INTERVAL_VERSION,
        "held_out_coverage": _original_test()["learned_90_interval_service_coverage"],
        "residual_risk_advisory_only": True,
    }
    return [
        _format_predictions(scenario, values, state, uncertainty)
        for scenario, values in zip(scenarios, learned)
    ]


def _format_predictions(
    scenario: TemporalScenario, learned: np.ndarray, state: dict[str, Any],
    uncertainty: dict[str, Any],
) -> dict[str, Any]:
    predictions: dict[str, Any] = {}
    for horizon, learned_values in zip(HORIZONS, learned):
        alternatives = {
            **{name: method(scenario, horizon) for name, method in POINT_METHODS.items()},
            "learned_random_forest": learned_values.tolist(),
        }
        selected = np.asarray(alternatives[state["selected_method"]])
        lower, upper = _bounds(selected[None, :], state["interval_offsets"][horizon])[0]
        services = {
            name: {
                "predicted": round(float(selected[index]), 4),
                "lower_90": round(float(lower[index]), 4),
                "upper_90": round(float(upper[index]), 4),
                "service_floor": SERVICES[name][1],
                "crosses_floor": bool(selected[index] < SERVICES[name][1]),
            }
            for index, name in enumerate(SERVICE_NAMES)
        }
        predictions[str(horizon)] = {
            "horizon_seconds": horizon,
            "method_used": state["selected_method"],
            "services": services,
            "residual_risk": {
                "predicted": round(float(selected[-1]), 4),
                "lower_90": round(float(lower[-1]), 4),
                "upper_90": round(float(upper[-1]), 4),
                "budget": RISK_LIMIT,
                "crosses_budget": bool(selected[-1] > RISK_LIMIT),
            },
            "alternatives": {
                name: {
                    "services": {
                        service: round(float(values[index]), 4)
                        for index, service in enumerate(SERVICE_NAMES)
                    },
                    "residual_risk": round(float(values[-1]), 4),
                }
                for name, values in alternatives.items()
            },
        }
    return {
        "model_version": state["model_version"],
        "method_used": state["selected_method"],
        "uncertainty": dict(uncertainty),
        "horizons": predictions,
    }


def _baseline_delta(
    baseline_rollouts: list[dict[str, Any]],
    candidate_rollouts: list[dict[str, Any]],
    touched: set[str],
) -> dict[str, Any]:
    rows = [
        service_safety_delta(
            before["summary"]["minimum_services"],
            after["summary"]["minimum_services"],
            touched,
        )
        for before, after in zip(baseline_rollouts, candidate_rollouts, strict=True)
    ]
    fields = (
        "preexisting_violations",
        "response_introduced_violations",
        "response_worsened_violations",
        "restored_services",
        "affected_ambient_violations",
    )
    return {
        **{field: sorted({name for row in rows for name in row[field]}) for field in fields},
        "absolute_safe": all(row["absolute_safe"] for row in rows),
        "relative_safe": all(row["relative_safe"] for row in rows),
        "requires_human_review": any(row["requires_human_review"] for row in rows),
    }


def _replace_actions(
    scenario: TemporalScenario, actions: tuple[str, ...]
) -> TemporalScenario:
    return replace(
        scenario,
        incidents=tuple(
            replace(incident, action=actions[index])
            for index, incident in enumerate(scenario.incidents)
        ),
    )


def evaluate_joint(
    incidents: list[dict[str, Any]],
    *,
    run_seed: int,
    run_id: int,
    tick: int,
    capacities: dict[str, float],
    active_leases: list[tuple[str, str]],
    observed_services: dict[str, float],
    history: tuple[dict[str, float], ...] = (),
    dependency_confidence: float = 1.0,
    current_actions: tuple[str, ...] | None = None,
    candidates: tuple[str, ...] = ACTIONS,
    simulation_replicates: int = 5,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Enumerate all one-to-three incident action combinations safely."""
    if not 1 <= len(incidents) <= 3:
        raise ValueError("Foresight planning supports one to three incidents")
    if len({item["device"] for item in incidents}) != len(incidents):
        raise ValueError("Joint planning requires distinct incident devices")
    if any(item["device"] not in PROFILES for item in incidents):
        raise ValueError("Unknown device in joint response plan")
    if not candidates or any(action not in ACTIONS for action in candidates):
        raise ValueError("Unknown defensive action in joint response plan")
    if not 1 <= simulation_replicates <= 12:
        raise ValueError("Simulation replicate count must be between 1 and 12")

    context = dict(context or {})
    seed = int(run_seed) ^ (int(run_id) * 65537) ^ int(tick)
    base = TemporalScenario(
        seed=seed,
        incidents=tuple(
            TemporalIncident(
                device=item["device"],
                telemetry=dict(item.get("latest") or item["telemetry"]),
                action="monitor",
            )
            for item in incidents
        ),
        capacities=capacities,
        active_leases=tuple(active_leases),
        observed_services=observed_services,
        service_history=history,
        workload_shock=float(context.get("workload_shock", 0.0)),
        ambient_faults={
            str(key): _clamp(value)
            for key, value in context.get("ambient_faults", {}).items()
        },
        failover_delay_s=int(context.get("failover_delay_s", 10)),
        response_effectiveness=float(context.get("response_effectiveness", 1.0)),
        dependency_confidence=_clamp(
            context.get("dependency_confidence", dependency_confidence)
        ),
        hidden_dependency=(
            tuple(context["hidden_dependency"])
            if context.get("hidden_dependency")
            else None
        ),
    )
    started = time.perf_counter()
    common_seeds = [
        seed + replicate * 137 + 200_003 for replicate in range(simulation_replicates)
    ]
    # The preflight models the same delayed switchover as verification using
    # different random draws. Verification still owns the post-apply decision.
    stress_seeds = [seed + 250_027 + replicate * 151 for replicate in range(2)]

    def preflight(scenario):
        return [rollout(scenario, seed=value) for value in common_seeds] + [
            rollout(scenario, seed=value, verification=True) for value in stress_seeds
        ]

    baseline_scenario = _replace_actions(
        base,
        current_actions or tuple("monitor" for _ in incidents),
    )
    baseline_rollouts = preflight(baseline_scenario)
    baseline_services = {
        name: float(
            np.mean(
                [
                    row["horizons"]["60"]["service_health"][name]
                    for row in baseline_rollouts
                ]
            )
        )
        for name in SERVICE_NAMES
    }
    baseline_violations = sorted(
        {
            service
            for outcome in baseline_rollouts
            for service, (_groups, floor, _weight) in SERVICES.items()
            if outcome["summary"]["minimum_services"][service] < floor
        }
    )
    touched = {service for incident in incidents for service in downstream(incident["device"])}
    combos = tuple(itertools.product(candidates, repeat=len(incidents)))
    scenarios = [_replace_actions(base, combo) for combo in combos]
    forecasts = predict_many(scenarios)
    rows: list[dict[str, Any]] = []
    for combo, candidate_scenario, forecast in zip(combos, scenarios, forecasts, strict=True):
        observed = preflight(candidate_scenario)
        services = {
            name: float(
                np.mean(
                    [
                        outcome["horizons"]["60"]["service_health"][name]
                        for outcome in observed
                    ]
                )
            )
            for name in SERVICE_NAMES
        }
        worst_service = {
            name: min(
                outcome["horizons"]["60"]["service_health"][name]
                for outcome in observed
            )
            for name in SERVICE_NAMES
        }
        worst_risk = max(
            outcome["horizons"]["60"]["residual_risk"] for outcome in observed
        )
        peak_risk = max(
            step["residual_risk"] for outcome in observed for step in outcome["observations"]
        )
        delta = _baseline_delta(baseline_rollouts, observed, touched)
        affected_ambient = delta["affected_ambient_violations"]
        action_cost = sum(
            {"monitor": 0.0, "restrict": 0.04, "rate_limit": 0.08,
             "partial": 0.19, "isolate": 0.40}[action]
            for action in combo
        )
        minimum_lower = (
            min(
                forecast["horizons"]["60"]["services"][service]["lower_90"]
                for service in touched
            )
            if touched
            else 1.0
        )
        conservative_violation = [
            service
            for service in touched
            if forecast["horizons"]["60"]["services"][service]["lower_90"]
            < SERVICES[service][1]
        ]
        residual_budget_ok = all(
            not outcome["summary"]["any_residual_budget_breach"]
            for outcome in observed
        )
        safety_ok = delta["relative_safe"]
        review_required = delta["requires_human_review"]
        feasible = residual_budget_ok and safety_ok and not review_required
        uncertainty_penalty = sum(
            max(
                0.0,
                SERVICES[service][1]
                - forecast["horizons"]["60"]["services"][service]["lower_90"],
            )
            for service in touched
        )
        score = (
            4.0 * (1.0 - min(services.values()))
            + 1.3 * (1.0 - float(np.mean(list(services.values()))))
            + 0.8 * peak_risk
            + action_cost
            + 0.25 * uncertainty_penalty
        )
        rows.append(
            {
                "actions": {
                    incident["id"]: combo[index]
                    for index, incident in enumerate(incidents)
                },
                "action_tuple": list(combo),
                "feasible": feasible,
                "requires_human_review": review_required,
                "risk_budget_ok": residual_budget_ok,
                "relative_service_safe": delta["relative_safe"],
                "absolute_service_safe": delta["absolute_safe"],
                "safety": delta,
                "affected_ambient_violations": affected_ambient,
                "conservative_service_rejections": conservative_violation,
                "uncertainty_penalty": round(float(uncertainty_penalty), 4),
                "minimum_predicted_lower_bound": round(float(minimum_lower), 4),
                "predicted": {
                    str(horizon): forecast["horizons"][str(horizon)]
                    for horizon in HORIZONS
                },
                "simulated_counterfactual": {
                    "mean_services_60s": {
                        name: round(value, 4) for name, value in services.items()
                    },
                    "worst_services_60s": {
                        name: round(value, 4) for name, value in worst_service.items()
                    },
                    "worst_residual_60s": round(float(worst_risk), 4),
                    "peak_residual_through_60s": peak_risk,
                    "mean_weighted_availability_60s": round(
                        float(
                            np.mean(
                                [
                                    outcome["horizons"]["60"]["weighted_availability"]
                                    for outcome in observed
                                ]
                            )
                        ),
                        4,
                    ),
                    "floor_violations": sorted(
                        {
                            name
                            for outcome in observed
                            for step in outcome["observations"]
                            for name in step["floor_violations"]
                        }
                    ),
                    "first_floor_breach_seconds": [
                        outcome["summary"]["first_service_floor_breach_s"]
                        for outcome in observed
                    ],
                    "first_risk_breach_seconds": [
                        outcome["summary"]["first_residual_budget_breach_s"]
                        for outcome in observed
                    ],
                },
                "operational_disruption_cost": round(action_cost, 4),
                "reversible": True,
                "score": round(float(score), 6),
            }
        )
    rows.sort(key=lambda row: (not row["feasible"], row["score"], row["action_tuple"]))
    feasible = [row for row in rows if row["feasible"]]
    selected = feasible[0] if feasible else None
    elapsed_ms = (time.perf_counter() - started) * 1000
    return {
        "model_version": MODEL_VERSION,
        "forecast_method": forecasts[0]["method_used"],
        "run_seed": run_seed,
        "run_id": run_id,
        "tick": tick,
        "scenario_snapshot": {
            "capacities": capacities,
            "active_leases": [list(item) for item in active_leases],
            "observed_services": observed_services,
            "service_history": list(history),
            "incident_ids": [item["id"] for item in incidents],
            "incident_devices": [item["device"] for item in incidents],
            "current_actions": list(current_actions or ()),
            "context": {
                "workload_shock": base.workload_shock,
                "ambient_faults": base.ambient_faults,
                "failover_delay_s": base.failover_delay_s,
                "response_effectiveness": base.response_effectiveness,
                "dependency_confidence": base.dependency_confidence,
                "hidden_dependency": base.hidden_dependency,
            },
        },
        "baseline": {
            "mean_services_60s": {
                name: round(value, 4) for name, value in baseline_services.items()
            },
            "preexisting_violations": baseline_violations,
            "replicates": len(baseline_rollouts),
        },
        "selected": selected,
        "human_review_required": selected is None,
        "rejection_reasons": (
            sorted(
                {
                    reason
                    for row in rows
                    for reason, rejected in (
                        ("Residual threat budget exceeded", not row["risk_budget_ok"]),
                        ("Response introduces or worsens a service-floor violation", not row["relative_service_safe"]),
                        ("Affected ambient service failure needs analyst review", row["requires_human_review"]),
                    )
                    if rejected
                }
            )
            if selected is None
            else []
        ),
        "evaluated_combinations": len(rows),
        "candidate_count": len(candidates),
        "planning_replicates": len(baseline_rollouts),
        "planning_stress_seeds": stress_seeds,
        "verification_seeds": [
            seed + replicate * 173 + 300_007 for replicate in range(3)
        ],
        "selection_latency_ms": round(elapsed_ms, 3),
        "candidates": rows,
    }


def verify_joint(
    incidents: list[dict[str, Any]],
    *,
    selected_actions: dict[str, str],
    predicted_services: dict[str, float],
    predicted_residual: float,
    current_actions: tuple[str, ...],
    run_seed: int,
    run_id: int,
    tick: int,
    capacities: dict[str, float],
    active_leases: list[tuple[str, str]],
    observed_services: dict[str, float],
    history: tuple[dict[str, float], ...] = (),
    verification_seeds: tuple[int, ...] = (300_007, 300_180, 300_353),
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify a selected plan with new simulator seeds and perturbed failover."""
    context = dict(context or {})
    seed = int(run_seed) ^ (int(run_id) * 65537) ^ int(tick)
    base = TemporalScenario(
        seed=seed,
        incidents=tuple(
            TemporalIncident(
                device=item["device"],
                telemetry=dict(item.get("latest") or item["telemetry"]),
                action="monitor",
            )
            for item in incidents
        ),
        capacities=capacities,
        active_leases=tuple(active_leases),
        observed_services=observed_services,
        service_history=history,
        workload_shock=float(context.get("workload_shock", 0.0)),
        ambient_faults={
            str(key): _clamp(value)
            for key, value in context.get("ambient_faults", {}).items()
        },
        failover_delay_s=int(context.get("failover_delay_s", 10)),
        response_effectiveness=float(context.get("response_effectiveness", 1.0)),
        dependency_confidence=_clamp(context.get("dependency_confidence", 1.0)),
        hidden_dependency=(
            tuple(context["hidden_dependency"])
            if context.get("hidden_dependency")
            else None
        ),
    )
    baseline_scenario = _replace_actions(base, current_actions)
    action_tuple = tuple(selected_actions[item["id"]] for item in incidents)
    applied_scenario = _replace_actions(base, action_tuple)
    baseline_rollouts = [
        rollout(
            baseline_scenario,
            seed=seed + current_seed,
            verification=True,
        )
        for current_seed in verification_seeds
    ]
    observed = [
        rollout(
            applied_scenario,
            seed=seed + current_seed,
            verification=True,
        )
        for current_seed in verification_seeds
    ]
    touched = {
        service
        for incident in incidents
        for service in downstream(incident["device"])
        if service in SERVICES
    }
    floor_safe = True
    ambient_review = False
    safety_results = []
    for baseline_run, applied_run in zip(baseline_rollouts, observed):
        safety = service_safety_delta(
            baseline_run["summary"]["minimum_services"],
            applied_run["summary"]["minimum_services"],
            touched,
        )
        safety_results.append(safety)
        floor_safe = floor_safe and safety["relative_safe"]
        ambient_review = ambient_review or safety["requires_human_review"]
    risk_safe = all(
        not item["summary"]["any_residual_budget_breach"] for item in observed
    )
    mean_services = {
        service: round(
            float(
                np.mean(
                    [
                        item["horizons"]["60"]["service_health"][service]
                        for item in observed
                    ]
                )
            ),
            4,
        )
        for service in SERVICE_NAMES
    }
    mean_residual = round(
        float(
            np.mean(
                [
                    item["horizons"]["60"]["residual_risk"] for item in observed
                ]
            )
        ),
        4,
    )
    service_error = max(
        (
            abs(mean_services[service] - predicted_services.get(service, 1.0))
            for service in SERVICE_NAMES
        ),
        default=0.0,
    )
    risk_error = abs(mean_residual - float(predicted_residual))
    return {
        "source": "independent synthetic temporal verification",
        "twin_version": "o3-temporal-twin-1.0",
        "seeds": [seed + value for value in verification_seeds],
        "replicates": len(verification_seeds),
        "verification_mode": "fresh seeds with delayed failover perturbation",
        "verified": bool(risk_safe and floor_safe and not ambient_review),
        "risk_budget_safe": risk_safe,
        "relative_service_safe": floor_safe,
        "requires_human_review": ambient_review,
        "safety_by_replicate": safety_results,
        "observed_mean_services_60s": mean_services,
        "observed_mean_residual_60s": mean_residual,
        "residual_budget": RISK_LIMIT,
        "observed_floor_breaches": sorted(
            {
                service
                for item in observed
                for step in item["observations"]
                for service in step["floor_violations"]
            }
        ),
        "predicted_mean_services_60s": predicted_services,
        "predicted_mean_residual_60s": predicted_residual,
        "prediction_observation_service_error_max": round(service_error, 4),
        "prediction_observation_risk_error": round(risk_error, 4),
        "prediction_disagreement": service_error > 0.15,
        "learned_risk_disagreement_advisory": risk_error > 0.20,
        "observations": observed,
    }


def model_report() -> dict[str, Any]:
    return _public_metrics()


@lru_cache(maxsize=1)
def _independent_test() -> dict[str, Any]:
    return _evaluate_test(
        engine(),
        tuple(INDEPENDENT_TEST_PROFILES),
        INDEPENDENT_TEST_SEEDS,
        STRESS_EPISODES,
        generator=_stress_scenario,
    )


def fit_and_evaluate() -> dict[str, Any]:
    """Return the complete deterministic multi-family forecast evaluation."""
    return {
        **model_report(),
        "independent_test": _independent_test(),
        "model_training_seed": TRAIN_SEED,
        "dataset_configuration": {
            "training_families": list(TRAIN_FAMILIES),
            "validation_families": list(VALIDATION_FAMILIES),
            "test_families": list(TEST_FAMILIES),
            "test_seeds": list(TEST_SEEDS),
            "independent_test_profiles": INDEPENDENT_TEST_PROFILES,
            "independent_test_seeds": list(INDEPENDENT_TEST_SEEDS),
            "calibration_profiles": CALIBRATION_PROFILES,
            "calibration_seeds": list(CALIBRATION_SEEDS),
            "episodes_per_stress_family_per_seed": STRESS_EPISODES,
            "episodes_per_training_family_per_seed": 8,
            "episodes_per_validation_family_per_seed": 8,
            "episodes_per_test_family_per_seed": 6,
            "scenario_generator": "o3-foresight-temporal-1.0",
            "ground_truth_is_feature": False,
        },
    }
