"""Seeded temporal digital twin for isolated, synthetic campus outcomes.

The twin shares the campus topology, but its time evolution is independent of
the static planner and probe: it models correlated workload, response
effectiveness, shared congestion, delayed gateway failover, and service recovery
hysteresis. Scenario-generation metadata is intentionally separate from the
telemetry and forecast feature vector.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import random
from typing import Any

from campus import ACTIONS, RISK_LIMIT, SERVICES, demands, health
from telemetry import PROFILES, features

TWIN_VERSION = "o3-temporal-twin-1.0"
HORIZONS = (15, 30, 60)
STEP_SECONDS = 5
SERVICE_NAMES = tuple(SERVICES)

# These dynamics are a separately measured simulator, not the planner's
# ESTIMATES retention factors in campus.py.
THREAT_RETENTION = {
    "monitor": (1.0, 1.0, 1.0, 1.0),
    "restrict": (0.96, 0.25, 0.31, 0.98),
    "rate_limit": (0.24, 0.77, 0.65, 0.98),
    "partial": (0.16, 0.18, 0.22, 0.61),
    "isolate": (0.015, 0.015, 0.015, 0.02),
    "human_escalation": (1.0, 1.0, 1.0, 1.0),
}
CAPACITY_FACTOR = {
    "monitor": 1.0,
    "restrict": 0.995,
    "rate_limit": 0.98,
    "partial": 0.89,
    "isolate": 0.0,
    "human_escalation": 1.0,
}


@dataclass(frozen=True)
class TemporalIncident:
    device: str
    telemetry: dict[str, Any]
    action: str = "monitor"
    threat_active: bool = True


@dataclass(frozen=True)
class TemporalScenario:
    seed: int
    incidents: tuple[TemporalIncident, ...] = ()
    capacities: dict[str, float] = field(default_factory=dict)
    active_leases: tuple[tuple[str, str], ...] = ()
    observed_services: dict[str, float] = field(default_factory=dict)
    service_history: tuple[dict[str, float], ...] = ()
    family: str = "runtime"
    workload_shock: float = 0.0
    ambient_faults: dict[str, float] = field(default_factory=dict)
    failover_delay_s: int = 10
    response_effectiveness: float = 1.0
    dependency_confidence: float = 1.0
    hidden_dependency: tuple[str, str] | None = None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, value))


def capacity_state(scenario: TemporalScenario) -> dict[str, float]:
    return {
        device: _clamp(float(scenario.capacities.get(device, 1.0)))
        for device in PROFILES
    }


def initial_services(scenario: TemporalScenario) -> dict[str, float]:
    if scenario.observed_services:
        return {
            name: _clamp(float(scenario.observed_services.get(name, 1.0)))
            for name in SERVICE_NAMES
        }
    capacity = capacity_state(scenario)
    controls: dict[str, list[str]] = {device: [] for device in PROFILES}
    for device, action in scenario.active_leases:
        if device in controls and action in CAPACITY_FACTOR:
            controls[device].append(action)
    for incident in scenario.incidents:
        if incident.device in controls and incident.action in CAPACITY_FACTOR:
            controls[incident.device].append(incident.action)
    for device, actions in controls.items():
        if actions:
            capacity[device] *= min(CAPACITY_FACTOR[action] for action in actions)
    return health(capacity)


def forecast_features_state(scenario: TemporalScenario) -> dict[str, Any]:
    """Return only information known at forecast time; omit scenario truth."""
    return {
        "seed": scenario.seed,
        "incidents": [
            {"device": item.device, "telemetry": item.telemetry, "action": item.action}
            for item in scenario.incidents
        ],
        "capacities": capacity_state(scenario),
        "active_leases": [list(item) for item in scenario.active_leases],
        "observed_services": initial_services(scenario),
        "service_history": [dict(item) for item in scenario.service_history],
        "failover_delay_s": int(scenario.failover_delay_s),
        "dependency_confidence": _clamp(scenario.dependency_confidence),
    }


def rollout(
    scenario: TemporalScenario,
    *,
    horizons: tuple[int, ...] = HORIZONS,
    seed: int | None = None,
    verification: bool = False,
) -> dict[str, Any]:
    """Run a reproducible five-second-step observation through at most 60 s."""
    if not scenario.incidents and not scenario.active_leases:
        # Benign and baseline rollouts are valid; they still experience workload
        # variation, temporary faults, failover and recovery lag.
        pass
    for incident in scenario.incidents:
        if incident.device not in PROFILES:
            raise ValueError(f"Unknown campus device {incident.device}")
        if incident.action not in THREAT_RETENTION:
            raise ValueError(f"Unknown defensive action {incident.action}")
    if any(h <= 0 or h > 300 or h % STEP_SECONDS for h in horizons):
        raise ValueError("Horizons must be positive multiples of five seconds")

    rng = random.Random(scenario.seed if seed is None else seed)
    max_horizon = max(horizons, default=0)
    steps = max_horizon // STEP_SECONDS
    base_capacity = capacity_state(scenario)
    device_actions: dict[str, list[str]] = {device: [] for device in PROFILES}
    for device, action in scenario.active_leases:
        if device in device_actions and action in CAPACITY_FACTOR:
            device_actions[device].append(action)
    for incident in scenario.incidents:
        device_actions[incident.device].append(incident.action)

    target_capacity = dict(base_capacity)
    for device, actions in device_actions.items():
        if actions:
            target_capacity[device] *= min(CAPACITY_FACTOR[action] for action in actions)
        target_capacity[device] *= 1.0 - _clamp(scenario.ambient_faults.get(device, 0.0))

    initial = initial_services(scenario)
    current_services = dict(initial)
    current_capacity = dict(base_capacity)
    loads = {device: 0.18 for device in PROFILES}
    channels: dict[str, list[float]] = {}
    action_for: dict[str, list[str]] = {}
    per_device_effect: dict[str, float] = {}
    for incident in scenario.incidents:
        vector = [float(v) for v in demands(incident.telemetry)]
        if incident.threat_active:
            channels.setdefault(incident.device, [0.0] * 4)
            channels[incident.device] = [
                max(a, b) for a, b in zip(channels[incident.device], vector)
            ]
        action_for.setdefault(incident.device, []).append(incident.action)
        ratios = features(incident.telemetry)
        loads[incident.device] = min(
            2.5,
            0.18 + max(0.0, float(ratios[0]) - 1.0) * 0.18,
        )
        per_device_effect[incident.device] = _clamp(
            float(scenario.response_effectiveness), 0.0, 1.25
        )

    for device, action in scenario.active_leases:
        action_for.setdefault(device, []).append(action)
    active_threat = {
        device: list(values) for device, values in channels.items()
    }
    effective = {
        device: _clamp(
            rng.gauss(per_device_effect.get(device, 0.96), 0.035), 0.2, 1.1
        )
        for device in channels
    }

    observations: list[dict[str, Any]] = []
    horizon_rows: dict[str, dict[str, Any]] = {}
    failover_started: int | None = None
    failed_over = False
    recovery_started: dict[str, int] = {}

    for step in range(1, steps + 1):
        seconds = step * STEP_SECONDS
        common_load = max(
            0.0,
            float(scenario.workload_shock)
            * (0.78 + 0.16 * (1 + __import__("math").sin(seconds / 19))),
        )
        load_now: dict[str, float] = {}
        for device in PROFILES:
            load = loads[device]
            noise = rng.gauss(0.0, 0.035)
            load_now[device] = max(
                0.02,
                load + common_load + noise,
            )
        # Campus-wide contention couples otherwise separate playbooks.
        utilization = sum(load_now.values()) / 4.4
        shared_pressure = _clamp((utilization - 0.66) * 0.36, 0.0, 0.32)

        for device in PROFILES:
            control_cost = min(
                (CAPACITY_FACTOR[action] for action in action_for.get(device, [])),
                default=1.0,
            )
            local_pressure = max(0.0, load_now[device] - 0.74) * 0.14
            target = _clamp(
                base_capacity[device] * control_cost
                * (1.0 - _clamp(scenario.ambient_faults.get(device, 0.0)))
                - shared_pressure
                - local_pressure
            )
            # Degradation is immediate. Device capacity recovers gradually after
            # load or an ambient fault clears.
            rate = 0.58 if target < current_capacity[device] else 0.24
            current_capacity[device] = _clamp(
                current_capacity[device]
                + rate * (target - current_capacity[device])
                + rng.gauss(0.0, 0.006)
            )

        # A surviving gateway does not become available to the backbone until
        # the configured failover timer expires.
        east = current_capacity["gateway"]
        west = current_capacity["standby"]
        if min(east, west) < 0.25 and max(east, west) >= 0.25:
            if failover_started is None:
                failover_started = seconds
            delay = max(0, int(scenario.failover_delay_s))
            if verification:
                delay = int(delay * 1.25)
            failed_over = seconds - failover_started >= delay
        elif east >= 0.25 and west >= 0.25:
            failover_started = None
            failed_over = False

        values = dict(current_capacity)
        for name, (groups, _threshold, _weight) in SERVICES.items():
            group_values: list[float] = []
            for group in groups:
                available = [values.get(provider, 0.0) for provider in group]
                if tuple(group) == ("gateway", "standby") and failover_started is not None and not failed_over:
                    available = [
                        value if value < 0.25 else 0.0
                        for value in available
                    ]
                group_values.append(max(available, default=0.0))
            raw = min(group_values, default=0.0)
            if scenario.hidden_dependency and scenario.hidden_dependency[0] == name:
                hidden_device = scenario.hidden_dependency[1]
                raw = min(raw, current_capacity.get(hidden_device, 1.0))
            # Incomplete dependency knowledge causes a bounded chance of an
            # unmodelled provider dip. The planner is told confidence, not which
            # hidden edge will fail in this rollout.
            missing = 1.0 - _clamp(scenario.dependency_confidence)
            if missing and rng.random() < missing * 0.12:
                raw *= rng.uniform(0.52, 0.86)
            previous = current_services[name]
            current_services[name] = _clamp(
                raw if raw < previous else previous + 0.52 * (raw - previous)
            )
            values[name] = current_services[name]

        residual_by_device: dict[str, float] = {}
        for device, vector in active_threat.items():
            controls = action_for.get(device, ["monitor"])
            retention = [
                min(THREAT_RETENTION[action][index] for action in controls)
                for index in range(4)
            ]
            factor = effective.get(device, 0.96)
            for index in range(4):
                growth = 1.012 + rng.random() * 0.018
                disturbance = rng.random() * 0.014
                vector[index] = max(
                    0.0,
                    (vector[index] * growth + disturbance)
                    * (1.0 - (1.0 - retention[index]) * factor),
                )
            if "human_escalation" in controls and seconds >= 30:
                vector[:] = [value * 0.62 for value in vector]
            residual_by_device[device] = max(vector, default=0.0)

        # Existing non-incident leases also affect the simulated residual only
        # when a signal exists on that device, matching the available evidence.
        residual = max(residual_by_device.values(), default=0.0)
        weighted = sum(
            current_services[name] * weight
            for name, (_groups, _threshold, weight) in SERVICES.items()
        ) / sum(spec[2] for spec in SERVICES.values())
        violations = [
            name
            for name, (_groups, floor, _weight) in SERVICES.items()
            if current_services[name] + 1e-9 < floor
        ]
        observation = {
            "seconds": seconds,
            "service_health": {
                name: round(current_services[name], 4) for name in SERVICE_NAMES
            },
            "residual_risk": round(residual, 4),
            "residual_by_device": {
                name: round(value, 4) for name, value in residual_by_device.items()
            },
            "weighted_availability": round(weighted, 4),
            "floor_violations": violations,
            "threat_contained": residual <= RISK_LIMIT,
            "shared_utilization": round(utilization, 4),
            "shared_pressure": round(shared_pressure, 4),
            "gateway_failover_active": bool(failover_started is not None),
            "gateway_failover_complete": bool(failed_over),
        }
        observations.append(observation)
        if seconds in horizons:
            horizon_rows[str(seconds)] = observation

    return {
        "twin_version": TWIN_VERSION,
        "seed": scenario.seed if seed is None else seed,
        "source": "synthetic_temporal_observation",
        "horizons": horizon_rows,
        "observations": observations,
        "summary": {
            "first_service_floor_breach_s": next(
                (
                    item["seconds"]
                    for item in observations
                    if item["floor_violations"]
                ),
                None,
            ),
            "first_residual_budget_breach_s": next(
                (
                    item["seconds"]
                    for item in observations
                    if item["residual_risk"] > RISK_LIMIT
                ),
                None,
            ),
            "any_service_floor_breach": any(
                item["floor_violations"] for item in observations
            ),
            "any_residual_budget_breach": any(
                item["residual_risk"] > RISK_LIMIT for item in observations
            ),
            "mean_weighted_availability": round(
                sum(item["weighted_availability"] for item in observations)
                / max(1, len(observations)),
                4,
            ),
            "minimum_services": {
                name: round(
                    min(
                        (item["service_health"][name] for item in observations),
                        default=initial.get(name, 1.0),
                    ),
                    4,
                )
                for name in SERVICE_NAMES
            },
        },
    }


def scenario_from_snapshot(data: dict[str, Any]) -> TemporalScenario:
    """Validate and restore a JSON-compatible deterministic simulator snapshot."""
    incidents = tuple(
        TemporalIncident(
            device=str(row["device"]),
            telemetry=dict(row["telemetry"]),
            action=str(row.get("action", "monitor")),
            threat_active=bool(row.get("threat_active", True)),
        )
        for row in data.get("incidents", [])
    )
    if len(incidents) > 3:
        raise ValueError("Temporal scenarios support at most three incidents")
    return TemporalScenario(
        seed=int(data["seed"]),
        incidents=incidents,
        capacities={str(k): float(v) for k, v in data.get("capacities", {}).items()},
        active_leases=tuple(
            (str(item[0]), str(item[1])) for item in data.get("active_leases", [])
        ),
        observed_services={
            str(k): float(v)
            for k, v in data.get("observed_services", {}).items()
        },
        service_history=tuple(
            {str(k): float(v) for k, v in item.items()}
            for item in data.get("service_history", [])
        ),
        family=str(data.get("family", "runtime")),
        workload_shock=float(data.get("workload_shock", 0.0)),
        ambient_faults={
            str(k): float(v) for k, v in data.get("ambient_faults", {}).items()
        },
        failover_delay_s=int(data.get("failover_delay_s", 10)),
        response_effectiveness=float(data.get("response_effectiveness", 1.0)),
        dependency_confidence=float(data.get("dependency_confidence", 1.0)),
        hidden_dependency=(
            tuple(data["hidden_dependency"])
            if data.get("hidden_dependency")
            else None
        ),
    )
