"""O3 proof of concept. All telemetry, devices and actions are simulated."""
from dataclasses import dataclass, asdict, replace
from datetime import datetime, timezone
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix

@dataclass(frozen=True)
class Device:
    id: str
    name: str
    critical: bool
    essential_rate: float
    ordinary_rate: float

DEVICES = {d.id:d for d in [Device('camera','Camera',False,8,24), Device('sensor','Medical sensor (simulated)',True,4,3), Device('lock','Smart lock',True,2,2)]}
FEATURES = ['essential_rate','ordinary_rate','unexpected_rate','failed_rate']
ACTIONS = ['monitor','rate_limit','restrict','isolate']

@dataclass(frozen=True)
class Traffic:
    essential_rate: float
    ordinary_rate: float
    unexpected_rate: float
    failed_rate: float
    def vector(self): return [getattr(self, f) for f in FEATURES]

def sample(device, rng, scenario='normal'):
    vals = [max(.1,rng.normal(device.essential_rate,device.essential_rate*.12)), max(.1,rng.normal(device.ordinary_rate,device.ordinary_rate*.15)), rng.uniform(0,.35), rng.uniform(0,.4)]
    if scenario=='surge': vals[1] *= rng.uniform(4,8)
    elif scenario=='unexpected': vals[2] = rng.uniform(8,20)
    elif scenario=='failures': vals[3] = rng.uniform(8,18)
    elif scenario!='normal': raise ValueError('Unknown scenario')
    return Traffic(*map(float,vals))

def train(seed=41):
    rng = np.random.default_rng(seed)
    return {k:IsolationForest(n_estimators=80, contamination=.04, random_state=seed, n_jobs=1).fit([sample(d,rng).vector() for _ in range(400)]) for k,d in DEVICES.items()}

def detect(models, device, traffic):
    x=[traffic.vector()]; model=models[device.id]
    margin=float(model.decision_function(x)[0]); ml_anomaly=margin<0
    rule_anomaly=bool(traffic.ordinary_rate>device.ordinary_rate*3 or traffic.unexpected_rate>3 or traffic.failed_rate>3)
    anomalous=ml_anomaly or rule_anomaly
    expected=[device.essential_rate,device.ordinary_rate,.175,.2]; scales=[device.essential_rate*.12,device.ordinary_rate*.15,.15,.17]
    deviations=sorted([(f,round(abs(v-b)/s,2)) for f,v,b,s in zip(FEATURES,traffic.vector(),expected,scales)], key=lambda a:-a[1])
    return {'anomalous':anomalous,'ml_anomaly':ml_anomaly,'rule_anomaly':rule_anomaly,'model_margin':round(margin,5),'priority':('critical' if device.critical else 'high') if anomalous else 'normal','largest_baseline_deviations':deviations[:2]}

def apply_policy(device, traffic, action):
    """Pure lab-state transformation, no OS/network changes."""
    if action=='monitor': return traffic
    if action=='isolate': return Traffic(0,0,0,0)
    if action=='restrict': return replace(traffic,unexpected_rate=0,failed_rate=0)
    if action=='rate_limit': return replace(traffic,ordinary_rate=min(traffic.ordinary_rate,device.ordinary_rate*1.3),unexpected_rate=min(traffic.unexpected_rate,1),failed_rate=min(traffic.failed_rate,1))
    raise ValueError(action)

def assess(device, original, resulting):
    # A synthetic service contract, not a calibrated security probability.
    excess=max(0,resulting.ordinary_rate-device.ordinary_rate*1.5)
    risk=excess+resulting.unexpected_rate+resulting.failed_rate
    availability=min(1,resulting.essential_rate/max(original.essential_rate,.01))
    return {'residual_excess_rate':round(risk,4),'service_availability':round(availability,4),'contained':risk<=2,'service_safe':not device.critical or availability>=.95}

def choose(device, traffic):
    outcomes=[]
    for action in ACTIONS:
        after=apply_policy(device,traffic,action); metric=assess(device,traffic,after)
        # Favor service continuity and less disruptive policies among feasible choices.
        outcomes.append({'action':action,**metric})
    candidates=[o for o in outcomes if o['contained'] and o['service_safe']]
    order={'monitor':0,'rate_limit':1,'restrict':2,'isolate':3}
    selected=min(candidates,key=lambda o:(1-o['service_availability'],o['residual_excess_rate'],order[o['action']])) if candidates else None
    return selected,outcomes

class Lab:
    def __init__(self, seed=2026):
        self.rng=np.random.default_rng(seed); self.models=train(); self.incidents={}; self.audit=[]; self.counter=0
    def log(self, id, event, **details):
        entry={'incident_id':id,'event':event,'time':datetime.now(timezone.utc).isoformat(),**details}; self.audit.append(entry); return entry
    def run(self, device_id, scenario):
        d=DEVICES[device_id]; original=sample(d,self.rng,scenario); detection=detect(self.models,d,original)
        self.counter+=1; id=f'O3-{self.counter:04d}'
        rec={'id':id,'device':asdict(d),'scenario':scenario,'telemetry':asdict(original),'detection':detection,'state':'monitoring','policy':'monitor','candidates':[],'verification':None}
        self.incidents[id]=rec; self.log(id,'telemetry_received'); self.log(id,'ml_triage',result=detection)
        if not detection['anomalous']: return rec
        selected,outcomes=choose(d,original); rec['candidates']=outcomes
        if not selected or selected['action']=='monitor':
            rec['state']='needs_review'; self.log(id,'escalated',reason='No justified automatic containment'); return rec
        action=selected['action']; rec['previous_policy']='monitor'; rec['policy']=action; self.log(id,'playbook_executed',action=action,previous_policy='monitor')
        # Read back new simulated state and evaluate safety invariants.
        after=apply_policy(d,original,rec['policy']); rec['post_action_telemetry']=asdict(after); verified=assess(d,original,after); rec['verification']=verified
        self.log(id,'playbook_verified',result=verified)
        if verified['contained'] and verified['service_safe']: rec['state']='contained'
        else: rec['policy']='monitor'; rec['state']='needs_review'; self.log(id,'safety_rollback')
        return rec
    def recover(self,id):
        rec=self.incidents[id]
        if rec['state']!='contained': raise ValueError('Only contained incidents can be recovered')
        d=DEVICES[rec['device']['id']]
        # Explicit synthetic recovery event; do not mistake it for evidence of real remediation.
        clean=sample(d,self.rng,'normal'); restored=assess(d,clean,clean)
        if not restored['contained'] or not restored['service_safe']: raise ValueError('Recovery verification failed')
        rec['policy']=rec['previous_policy']; rec['state']='recovered'; rec['recovery_telemetry']=asdict(clean); self.log(id,'rollback_verified',restored_policy=rec['policy'],result=restored)
        return rec

def benchmark():
    models=train(); rng=np.random.default_rng(903); y=[]; pred=[]; ml_pred=[]; actions=[]
    for d in DEVICES.values():
        for scenario in ['normal','surge','unexpected','failures']:
            for _ in range(80):
                t=sample(d,rng,scenario); label=scenario!='normal'; det=detect(models,d,t); p=det['anomalous']; y.append(int(label)); pred.append(int(p)); ml_pred.append(int(det['ml_anomaly']))
                if label:
                    base=assess(d,t,apply_policy(d,t,'isolate' if p else 'monitor'))
                    selected,_=choose(d,t) if p else (None,[])
                    actual=assess(d,t,apply_policy(d,t,selected['action'] if selected else 'monitor'))
                    actions.append((base,actual))
    precision,recall,f1,_=precision_recall_fscore_support(y,pred,average='binary',zero_division=0); tn,fp,fn,tp=confusion_matrix(y,pred,labels=[0,1]).ravel()
    def summary(i):
        a=[x[i] for x in actions]; return {'containment_rate':round(sum(x['contained'] for x in a)/len(a),4),'mean_service_availability':round(sum(x['service_availability'] for x in a)/len(a),4),'critical_service_safety_violations':sum(not x['service_safe'] for x in a)}
    ml_p,ml_r,ml_f,_=precision_recall_fscore_support(y,ml_pred,average='binary',zero_division=0)
    return {'ml_only':{'precision':round(float(ml_p),4),'recall':round(float(ml_r),4),'f1':round(float(ml_f),4)},'scope':'synthetic held-out seed, same generator family; no real-world performance claim','samples':len(y),'precision':round(float(precision),4),'recall':round(float(recall),4),'f1':round(float(f1),4),'false_positive_rate':round(float(fp/(tn+fp)),4),'confusion_matrix':[[int(tn),int(fp)],[int(fn),int(tp)]],'malicious_scenarios':len(actions),'fixed_isolation_baseline':summary(0),'o3':summary(1)}

if __name__=='__main__':
    import json
    lab=Lab(); rec=lab.run('sensor','unexpected'); print(json.dumps(rec,indent=2));
    if rec['state']=='contained': print('Recovery:',lab.recover(rec['id'])['state'])
    print(json.dumps(benchmark(),indent=2))
