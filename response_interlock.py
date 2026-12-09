"""Current-snapshot checks for analyst-approved simulated responses."""

from campus import RISK_LIMIT, SERVICES, downstream, probe, service_safety_delta
from telemetry import PROFILES


def dependencies(incidents):
    affected = {service for incident in incidents for service in downstream(incident["device"])}
    devices = {incident["device"] for incident in incidents}
    support = {}
    for device in sorted(PROFILES):
        shared = sorted(affected.intersection(downstream(device)))
        if shared or device in devices:
            support[device] = shared
    return affected, support


def current_effects(incidents, actions, leases, lease_incidents, capacities, snapshot, observations):
    affected, support = dependencies(incidents)
    reviewed_capacities = snapshot["plan"]["scenario_snapshot"]["capacities"]
    reviewed_observations = snapshot.get("observations", {})
    device_changes = [
        {"device": device, "before": reviewed_capacities.get(device, 1),
         "after": capacities.get(device, 1), "services": services}
        for device, services in support.items()
        if reviewed_capacities.get(device, 1) != capacities.get(device, 1)
    ]
    new_flags = [
        {"device": device, "before": reviewed_observations.get(device), "after": observation,
         "services": support[device]}
        for device, observation in observations.items()
        if observation["flagged"] and reviewed_observations.get(device) != observation
    ]
    before = [(lease["device"], lease["action"]) for lease in leases]
    remaining = [lease for lease in leases if lease["owner"] not in actions]
    combined = [(lease["device"], lease["action"]) for lease in remaining]
    combined.extend((incident["device"], actions[incident["id"]]) for incident in incidents)
    overlapping = [
        {"incident_id": lease["owner"], "device": lease["device"], "action": lease["action"],
         "services": support[lease["device"]]}
        for lease in remaining if lease["device"] in support
    ]
    target = incidents[0]
    before_services = probe(target["device"], target["latest"], before, capacities)["service_health"]
    combined_services = probe(target["device"], target["latest"], combined, capacities)["service_health"]
    safety = service_safety_delta(before_services, combined_services, affected)
    risk = {
        incident["id"]: probe(incident["device"], incident["latest"], combined, capacities)["residual"]
        for incident in [*incidents, *lease_incidents] if incident["device"] in support
    }
    return {
        "device_changes": device_changes,
        "new_flags": new_flags,
        "overlapping_actions": overlapping,
        "service_limits": {
            service: {"floor": SERVICES[service][1], "before": before_services[service],
                      "combined": combined_services[service]}
            for service in sorted(affected)
        },
        "service_safety": safety,
        "combined_residual_risk": risk,
        "risk_limit": RISK_LIMIT,
    }
