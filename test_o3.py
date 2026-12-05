import unittest
from fastapi.testclient import TestClient
from api import app
from o3 import Lab, DEVICES, sample, choose, assess, apply_policy, benchmark
import numpy as np

class TestO3(unittest.TestCase):
    def test_critical_device_policy(self):
        d=DEVICES['sensor']; t=sample(d,np.random.default_rng(7),'unexpected'); result,_=choose(d,t)
        self.assertNotEqual(result['action'],'isolate'); self.assertTrue(result['contained']); self.assertTrue(result['service_safe'])
        self.assertFalse(assess(d,t,apply_policy(d,t,'isolate'))['service_safe'])
    def test_pipeline_and_rollback(self):
        lab=Lab(); r=lab.run('sensor','unexpected'); self.assertEqual(r['state'],'contained'); self.assertTrue(r['verification']['contained']); self.assertEqual(lab.recover(r['id'])['state'],'recovered'); self.assertEqual(r['policy'],'monitor'); self.assertTrue(any(a['event']=='rollback_verified' for a in lab.audit))
    def test_api(self):
        c=TestClient(app); self.assertEqual(c.get('/devices').status_code,200); r=c.post('/incidents',json={'device_id':'camera','scenario':'surge'}); self.assertEqual(r.status_code,200); self.assertEqual(r.json()['state'],'contained'); self.assertEqual(c.post('/incidents/'+r.json()['id']+'/recover').status_code,200); self.assertEqual(c.get('/audit').status_code,200)
        self.assertEqual(c.post('/incidents',json={'device_id':'outside-lab','scenario':'surge'}).status_code,422)
    def test_benchmark(self):
        b=benchmark(); self.assertEqual(b['samples'],960); self.assertEqual(b['o3']['critical_service_safety_violations'],0); self.assertGreater(b['o3']['mean_service_availability'],b['fixed_isolation_baseline']['mean_service_availability'])

if __name__=='__main__': unittest.main()
