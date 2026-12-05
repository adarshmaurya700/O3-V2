"""O3 v0.2: deterministic service dependency simulation. No real network effects."""
from dataclasses import asdict
from copy import deepcopy
from o3 import DEVICES, ACTIONS, Traffic, apply_policy, assess

# A service may have multiple mandatory dependencies. Values are normalized
# fractions of nominal capacity; the model uses bottleneck (minimum) semantics.
SERVICES = {
    'medical_monitor': {'depends_on': ['sensor'], 'min_health': .95, 'weight': 5},
    'care_console': {'depends_on': ['medical_monitor'], 'min_health': .95, 'weight': 5},
    'video_monitor': {'depends_on': ['camera'], 'min_health': 0, 'weight': 2},
    'entry_control': {'depends_on': ['lock'], 'min_health': .95, 'weight': 4},
    'security_console': {'depends_on': ['video_monitor', 'entry_control'], 'min_health': 0, 'weight': 1},
}

def topology():
    return {'nodes': [{'id':k, 'type':'device', 'critical':d.critical} for k,d in DEVICES.items()]+[{'id':k,'type':'service',**s} for k,s in SERVICES.items()], 'edges':[{'source':p,'target':k} for k,s in SERVICES.items() for p in s['depends_on']]}

def health(device_id, traffic, policy):
    """Compute downstream effects from the simulated policy and observed traffic.

    A healthy unaffected device has unit health by assumption. Target health is
    the fraction of original essential traffic retained, capped at one.
    """
    d=DEVICES[device_id]; after=apply_policy(d,traffic,policy)
    values={k:1.0 for k in DEVICES}
    values[device_id]=min(1.0,after.essential_rate/max(traffic.essential_rate,.01))
    # Resolve topological dependencies, rejecting cycles and unknown references.
    pending=dict(SERVICES)
    while pending:
        ready=[k for k,s in pending.items() if all(p in values for p in s['depends_on'])]
        if not ready: raise ValueError('Unresolvable service dependency graph')
        for k in ready:
            values[k]=min(values[p] for p in pending.pop(k)['depends_on'])
    return after,values

def evaluate(device_id, traffic, policy):
    d=DEVICES[device_id]; after,values=health(device_id,traffic,policy)
    local=assess(d,traffic,after)
    violations=[k for k,s in SERVICES.items() if values[k]<s['min_health']]
    weight=sum(s['weight'] for s in SERVICES.values())
    availability=sum(values[k]*s['weight'] for k,s in SERVICES.items())/weight
    return {'action':policy,**local,'service_health':values,'critical_service_violations':violations,'weighted_service_availability':round(availability,4),'safe':local['service_safe'] and not violations,'affected_services':[k for k in SERVICES if values[k]<1]}

def compare(device_id, traffic):
    outcomes=[evaluate(device_id,traffic,a) for a in ACTIONS]
    candidates=[o for o in outcomes if o['contained'] and o['safe']]
    # Enforce hard constraints first, then preserve services, then minimize disruption.
    # Residual risk is a tie-breaker after the containment threshold is met.
    order={a:i for i,a in enumerate(ACTIONS)}
    best=min(candidates,key=lambda o:(-o['weighted_service_availability'],order[o['action']],o['residual_excess_rate'])) if candidates else None
    return best,outcomes

def execute(device_id,traffic,policy):
    """Per-incident isolated state. Snapshot is independent from the current policy."""
    state={'device_id':device_id,'policy':'monitor','telemetry':asdict(traffic)}
    snapshot=deepcopy(state)
    state['policy']=policy
    return snapshot,state

def verify(state):
    return evaluate(state['device_id'],Traffic(**state['telemetry']),state['policy'])

def rollback(snapshot):
    return deepcopy(snapshot)

if __name__=='__main__':
    import json
    from o3 import sample
    import numpy as np
    t=sample(DEVICES['sensor'],np.random.default_rng(7),'unexpected')
    best,outcomes=compare('sensor',t)
    print(json.dumps({'selected':best,'alternatives':outcomes},indent=2))
