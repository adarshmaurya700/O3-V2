"""Shared service dependencies, candidate evaluation and simulated probe readback."""

from math import floor
from graph_engine import SERVICES as ORIGINAL
from telemetry import PROFILES, features

# Each tuple is an OR group. All groups are required. Definitions are topological.
SERVICES = {
    "backbone": ([("gateway", "standby")], 0.95, 5),
    "medical_monitor": (
        [("sensor",), ("backbone",)],
        ORIGINAL["medical_monitor"]["min_health"],
        5,
    ),
    "care_console": ([("medical_monitor",)], 0.95, 5),
    "video_monitor": ([("camera",), ("backbone",)], 0, 2),
    "entry_control": ([("lock",), ("reader",), ("backbone",)], 0.95, 4),
    "security_console": ([("video_monitor",), ("entry_control",)], 0, 1),
    "climate": ([("temp", "air"), ("backbone",)], 0.8, 2),
    "lighting": ([("light",), ("backbone",)], 0, 1),
}
ACTIONS = ("monitor", "restrict", "rate_limit", "partial", "isolate")
# Predicted fractions retained: traffic excess, peer excess, retries, corrupt frames, service capacity.
ESTIMATES = {
    "monitor": (1, 1, 1, 1, 1),
    "restrict": (1, 0.04, 0.08, 1, 0.995),
    "rate_limit": (0.11, 0.8, 0.6, 1, 0.98),
    "partial": (0.08, 0.05, 0.06, 0.42, 0.89),
    "isolate": (0, 0, 0, 0, 0),
}
RISK_LIMIT = 0.85


def demands(row):
    x = features(row)
    return (
        max(0, x[0] - 2.4),
        max(0, (row["destinations"] - 3) / 2),
        max(0, (row["failures"] - 2) / 2),
        max(0, (row["heartbeat_errors"] - 1) / 1.8),
    )


def signature(row):
    names = ("volume", "peers", "retries", "integrity")
    ds = demands(row)
    return names[max(range(4), key=ds.__getitem__)] if max(ds) > 0.5 else "behaviour"


def health(capacity):
    values = dict(capacity)
    for name, (groups, _, _) in SERVICES.items():
        values[name] = min(max(values[node] for node in group) for group in groups)
    return {name: round(values[name], 4) for name in SERVICES}


def topology():
    nodes = [
        dict(id=k, type="device", critical=p.device.critical, category=p.category)
        for k, p in PROFILES.items()
    ]
    edges = []
    for k, (groups, threshold, weight) in SERVICES.items():
        nodes.append(
            dict(
                id=k,
                type="service",
                critical=bool(threshold),
                threshold=threshold,
                weight=weight,
            )
        )
        for group in groups:
            edges.extend(
                dict(source=n, target=k, redundant=len(group) > 1) for n in group
            )
    return dict(nodes=nodes, edges=edges)


def downstream(key):
    reached = {key}
    for name, (groups, _, _) in SERVICES.items():
        if any(reached.intersection(group) for group in groups):
            reached.add(name)
    return sorted(reached - {key})


def metrics(risk, services):
    violations = [s for s, (_, minimum, _) in SERVICES.items() if services[s] < minimum]
    availability = sum(
        services[s] * weight for s, (_, _, weight) in SERVICES.items()
    ) / sum(s[2] for s in SERVICES.values())
    return dict(
        residual=round(risk, 3),
        availability=round(availability, 4),
        service_health=services,
        affected=[s for s, v in services.items() if v < 0.999],
        violations=violations,
        contained=risk <= RISK_LIMIT,
        safe=not violations,
    )


def service_safety_delta(baseline, candidate, affected=None):
    """Compare a response with current service state without hiding floor failures."""
    affected = set(SERVICES) if affected is None else set(affected)
    preexisting, introduced, worsened, restored = [], [], [], []
    for service, (_, minimum, _) in SERVICES.items():
        before = float(baseline.get(service, 1.0))
        after = float(candidate.get(service, 1.0))
        if before < minimum:
            preexisting.append(service)
            if after < before - 1e-4:
                worsened.append(service)
            elif after >= minimum:
                restored.append(service)
        elif after < minimum:
            introduced.append(service)
    affected_ambient = sorted(set(preexisting) & affected - set(restored))
    return dict(
        preexisting_violations=preexisting,
        response_introduced_violations=introduced,
        response_worsened_violations=worsened,
        restored_services=restored,
        affected_ambient_violations=affected_ambient,
        absolute_safe=not (preexisting or introduced or worsened),
        relative_safe=not (introduced or worsened),
        requires_human_review=bool(affected_ambient),
    )


def controls_for(leases, key):
    return [action for device, action in leases if device == key] or ["monitor"]


def predict(key, row, leases, conditions, action):
    combined = [*leases, (key, action)]
    capacity = {
        d: conditions.get(d, 1)
        * min(ESTIMATES[a][4] for a in controls_for(combined, d))
        for d in PROFILES
    }
    channels = demands(row)
    risk = max(
        value * min(ESTIMATES[a][i] for a in controls_for(combined, key))
        for i, value in enumerate(channels)
    )
    return metrics(risk, health(capacity))


def compare(key, row, leases, conditions):
    outcomes = []
    baseline = predict(key, row, leases, conditions, "monitor")
    affected = downstream(key)
    for order, action in enumerate(ACTIONS):
        result = predict(key, row, leases, conditions, action)
        reasons = []
        safety = service_safety_delta(
            baseline["service_health"], result["service_health"], affected
        )
        if not safety["relative_safe"]:
            reasons.append("Response introduces or worsens a service-floor violation")
        if safety["requires_human_review"]:
            reasons.append("Affected ambient service floor needs analyst review")
        if not result["contained"]:
            reasons.append("Residual risk above budget")
        # Weak behavioural evidence without measurable containment needs analyst triage.
        if signature(row) == "behaviour":
            reasons.append("Indeterminate containment target")
        outcomes.append(
            {
                **result,
                "action": action,
                "safe": safety["relative_safe"],
                "absolute_safe": safety["absolute_safe"],
                "safety": safety,
                "reversible": True,
                "reasons": reasons,
                "cost": round(
                    5 * (1 - result["availability"])
                    + 0.04 * order
                    + 0.02 * result["residual"],
                    4,
                ),
            }
        )
    feasible = [o for o in outcomes if not o["reasons"]]
    best = min(feasible, key=lambda o: o["cost"]) if feasible else None
    outcomes.append(
        dict(
            action="human_review",
            residual=outcomes[0]["residual"],
            availability=outcomes[0]["availability"],
            affected=outcomes[0]["affected"],
            violations=outcomes[0]["violations"],
            reversible=True,
            reasons=["Analyst decision required"]
            if not best
            else ["Automated response available"],
            cost=None,
        )
    )
    return best, outcomes


def probe(key, row, leases, conditions):
    # A separate discrete measurement model counts delivered frames in a 1000-beacon test.
    capacities = {}
    for device in PROFILES:
        count = floor(1000 * conditions.get(device, 1))
        policies = controls_for(leases, device)
        limits = {
            "monitor": 1000,
            "restrict": 994,
            "rate_limit": 975,
            "partial": 881,
            "isolate": 0,
        }
        capacities[device] = (
            floor(count * min(limits[a] for a in policies) / 1000) / 1000
        )
    counts = [round(v * 100) for v in demands(row)]
    # Integer rounding makes filter order observable. Use the campus pipeline
    # order even after the process restarts or a second incident adds a lease.
    active = set(controls_for(leases, key))
    for action in ACTIONS:
        if action not in active:
            continue
        if action == "isolate":
            counts = [0] * 4
        elif action == "restrict":
            counts[1] //= 22
            counts[2] //= 12
        elif action == "rate_limit":
            counts[0] //= 8
            counts[1] = counts[1] * 4 // 5
            counts[2] = counts[2] * 3 // 5
        elif action == "partial":
            counts = [counts[0] // 11, counts[1] // 18, counts[2] // 15, counts[3] // 2]
    return dict(
        **metrics(max(counts) / 100, health(capacities)),
        delivered_beacons=round(capacities[key] * 1000),
        observed_channels=counts,
    )


def priority(key, row, detection, repeats):
    descendants = downstream(key)
    parts = dict(
        anomaly=round(28 * min(1, detection["score"])),
        agreement=3 * detection["votes"],
        severity=round(min(20, 4 * max(demands(row)))),
        criticality=12 * int(PROFILES[key].device.critical),
        services=min(10, 2 * len(descendants)),
        repetition=min(8, 2 * (repeats - 1)),
        consequences=min(10, 3 * sum(SERVICES[s][1] > 0 for s in descendants)),
    )
    value = sum(parts.values())
    level = next(
        label
        for cutoff, label in [
            (80, "Critical"),
            (60, "High"),
            (40, "Medium"),
            (20, "Low"),
            (0, "Informational"),
        ]
        if value >= cutoff
    )
    return dict(score=value, level=level, factors=parts, downstream=descendants)


def playbook(key, kind):
    if PROFILES[key].device.critical:
        return "critical_containment"
    return {
        "volume": "traffic_surge",
        "peers": "communication",
        "retries": "communication",
    }.get(kind, "quarantine")


PLAYBOOKS = {
    "critical_containment": (
        "Critical service continuity",
        "Evidence on a critical device",
    ),
    "traffic_surge": (
        "Traffic surge response",
        "Excess volume on a non-critical device",
    ),
    "communication": ("Suspicious communication", "Excess peer connections or retries"),
    "quarantine": (
        "Device quarantine",
        "Non-critical device with integrity or ambiguous behavioural evidence",
    ),
}


def playbooks():
    return [
        dict(
            id=k,
            name=name,
            trigger=trigger,
            preconditions=[
                "Anomalous observation",
                "Current dependency state available",
            ],
            steps=[
                "Triage evidence",
                "Compare reversible policies",
                "Apply selected policy lease",
                "Read back service and traffic probes",
            ],
            expected="Residual units at or below 0.85 and all service floors met",
            failure="Release this incident's lease and escalate",
            rollback="Remove only this incident's policy lease",
            recovery="Require a newer clean observation and verify release",
        )
        for k, (name, trigger) in PLAYBOOKS.items()
    ]
