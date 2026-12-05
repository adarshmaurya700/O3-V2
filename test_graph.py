import unittest
import numpy as np
from fastapi.testclient import TestClient
from o3 import DEVICES, sample
from graph_engine import compare, evaluate, execute, verify, rollback
from graph_lab import GraphLab, graph_benchmark
from api import app

class GraphTests(unittest.TestCase):
    def setUp(self): self.t=sample(DEVICES['sensor'],np.random.default_rng(7),'unexpected')
    def test_cascading_impact(self):
        outcome=evaluate('sensor',self.t,'isolate'); self.assertEqual(set(outcome['affected_services']),{'medical_monitor','care_console'}); self.assertFalse(outcome['safe'])
    def test_select_safe(self):
        best,_=compare('sensor',self.t); self.assertTrue(best['contained']); self.assertTrue(best['safe']); self.assertNotEqual(best['action'],'isolate')
    def test_snapshot(self):
        snapshot,state=execute('sensor',self.t,'restrict'); self.assertTrue(verify(state)['contained']); restored=rollback(snapshot); self.assertEqual(restored,snapshot); self.assertFalse(verify(restored)['contained']); self.assertEqual(state['policy'],'restrict')
    def test_recovery(self):
        lab=GraphLab(); r=lab.run('sensor','unexpected'); self.assertEqual(r['state'],'contained'); r=lab.recover(r['id']); self.assertEqual(r['policy'],'monitor'); self.assertTrue(r['recovery_verification']['safe'])
    def test_topology_endpoint(self):
        client=TestClient(app); r=client.get('/topology'); self.assertEqual(r.status_code,200); self.assertEqual(len(r.json()['nodes']),8)
    def test_benchmark(self):
        b=graph_benchmark(); self.assertEqual(b['incidents'],360); self.assertEqual(b['graph_aware']['incidents_with_critical_service_violations'],0); self.assertGreater(b['graph_aware']['mean_weighted_service_availability'],b['fixed_isolation']['mean_weighted_service_availability'])
if __name__=='__main__': unittest.main()
