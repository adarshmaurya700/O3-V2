"""Graph-aware integration with the existing O3 detection engine."""
from dataclasses import asdict
from o3 import Lab, DEVICES, sample, detect
from graph_engine import compare, execute, verify, rollback, evaluate

class GraphLab(Lab):
    def run(self, device_id, scenario):
        d=DEVICES[device_id]; traffic=sample(d,self.rng,scenario); detection=detect(self.models,d,traffic)
        self.counter+=1; id=f'O3-{self.counter:04d}'
        rec={'id':id,'device':asdict(d),'scenario':scenario,'telemetry':asdict(traffic),'detection':detection,'state':'monitoring','policy':'monitor','candidates':[],'verification':None}
        self.incidents[id]=rec; self.log(id,'telemetry_received'); self.log(id,'ml_triage',result=detection)
        if not detection['anomalous']: return rec
        selected,outcomes=compare(device_id,traffic); rec['candidates']=outcomes; rec['selected']=selected
        self.log(id,'responses_simulated',result=outcomes)
        if not selected or selected['action']=='monitor':
            rec['state']='needs_review'; self.log(id,'escalated',reason='No justified automatic containment'); return rec
        snapshot,state=execute(device_id,traffic,selected['action']); rec['snapshot']=snapshot; rec['lab_state']=state; rec['policy']=state['policy']
        self.log(id,'playbook_executed',action=state['policy'])
        result=verify(state); rec['verification']=result; self.log(id,'playbook_verified',result=result)
        if result['contained'] and result['safe']: rec['state']='contained'
        else:
            rec['lab_state']=rollback(snapshot); rec['policy']=snapshot['policy']; rec['state']='needs_review'; self.log(id,'safety_rollback')
        return rec
    def recover(self,id):
        rec=self.incidents[id]
        if rec['state']!='contained': raise ValueError('Only contained incidents can be recovered')
        d=DEVICES[rec['device']['id']]; clean=sample(d,self.rng,'normal')
        restored=rollback(rec['snapshot']); restored['telemetry']=asdict(clean); result=verify(restored)
        if not result['contained'] or not result['safe']: raise ValueError('Recovery verification failed')
        rec['lab_state']=restored; rec['policy']=restored['policy']; rec['state']='recovered'; rec['recovery_telemetry']=asdict(clean); rec['recovery_verification']=result
        self.log(id,'rollback_verified',restored_policy=rec['policy'],result=result); return rec

def graph_benchmark():
    import numpy as np
    from o3 import train
    models=train(); rng=np.random.default_rng(101); rows=[]
    for d in DEVICES.values():
        for scenario in ['surge','unexpected','failures']:
            for _ in range(40):
                t=sample(d,rng,scenario); flagged=detect(models,d,t)['anomalous']; best,_=compare(d.id,t) if flagged else (None,[])
                rows.append((evaluate(d.id,t,'isolate' if flagged else 'monitor'),evaluate(d.id,t,best['action'] if best else 'monitor')))
    def metrics(i):
        r=[row[i] for row in rows]; n=len(r)
        return {'containment_rate':sum(x['contained'] for x in r)/n,'mean_weighted_service_availability':sum(x['weighted_service_availability'] for x in r)/n,'incidents_with_critical_service_violations':sum(bool(x['critical_service_violations']) for x in r)}
    return {'scope':'same simplified synthetic simulator for selection and evaluation; not real-world proof','incidents':len(rows),'fixed_isolation':metrics(0),'graph_aware':metrics(1)}
