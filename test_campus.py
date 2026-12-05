import concurrent.futures
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import numpy as np

from api import app
from campus import compare, health, priority, probe, service_safety_delta
from detection import detector, evaluate_models
from operations import Store
from telemetry import FEATURES, PROFILES, UNSEEN_PROFILES, dataset, features, observe
from temporal import TemporalIncident, TemporalScenario, rollout


def _recovery_windows(store, incident, count=3):
    store.command("remediate", {"id": incident["id"], "evidence": "synthetic_cleanup"})
    _clean_observations(store, incident["device"], count)


def _clean_observations(store, device, count):
    with store.transaction(False) as db:
        run = store.current(db)
        previous = db.execute(
            "SELECT body FROM samples WHERE run=? AND device=? ORDER BY id DESC LIMIT 1",
            (run["id"], device),
        ).fetchone()
        previous_tick = json.loads(previous[0])["tick"] if previous else 0
        synthetic_tick = max(int(run["tick"]), int(previous_tick))
        seed = int(run["seed"])
    for _ in range(count):
        for _attempt in range(100):
            synthetic_tick += 1
            row = observe(device, "normal", synthetic_tick, seed)
            if not detector().inspect(row)["flag"]:
                break
        else:
            raise AssertionError("Could not generate a clean synthetic sample")
        with store.transaction() as db:
            run = store.current(db)
            store.ingest(db, run, device, "normal", row)


class CampusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state.sqlite"
        self.store = Store(self.path)

    def inject(self, key="sensor", scenario="unexpected", request=None):
        return self.store.command(
            "inject", dict(device=key, scenario=scenario), request
        )

    def test_reproducible_and_no_truth_in_inputs(self):
        row = observe("camera", "backup", 24, 7)
        self.assertEqual(row, observe("camera", "backup", 24, 7))
        self.assertNotEqual(row, observe("camera", "backup", 25, 7))
        self.assertEqual(len(features(row)), len(FEATURES))
        self.assertNotIn("scenario", row)

    def test_holdout_and_metrics(self):
        previous = -1
        vectors = set()
        for split in ("train", "validation", "test"):
            rows, y = dataset(split)
            self.assertGreater(min(r["tick"] for r in rows), previous)
            previous = max(r["tick"] for r in rows)
            current = {tuple(features(r)) for r in rows}
            self.assertFalse(vectors & current)
            vectors.update(current)
            families = {a[1] for a in y}
            self.assertEqual("slow_fanout" in families, split == "test")
        result = evaluate_models()
        for m in result["models"].values():
            self.assertEqual(np.sum(m["matrix"]), result["test_windows"])
            self.assertLessEqual(m["detected_episodes"], m["incident_episodes"])

    def test_redundancy_and_cascade(self):
        caps = dict.fromkeys(PROFILES, 1)
        caps["gateway"] = 0
        self.assertEqual(health(caps)["care_console"], 1)
        caps["standby"] = 0.5
        self.assertEqual(health(caps)["entry_control"], 0.5)
        caps["sensor"] = 0
        self.assertEqual(health(caps)["care_console"], 0)

    def test_safety_and_escalation(self):
        row = observe("sensor", "unexpected", 1, 2027)
        found = detector().inspect(row)
        self.assertTrue(found["flag"])
        best, choices = compare("sensor", row, [], {})
        self.assertEqual(best["action"], "restrict")
        isolation = next(c for c in choices if c["action"] == "isolate")
        self.assertIn("care_console", isolation["violations"])
        risk = priority("sensor", row, found, 3)
        self.assertEqual(risk["score"], sum(risk["factors"].values()))
        self.assertEqual(
            self.inject("sensor", "integrity")["incident"]["state"], "human_review"
        )

    def test_concurrent_retries_dedup_and_restart(self):
        def run(_):
            return self.inject(request="retry-1")["incident"]["id"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(run, range(6)))
        self.assertEqual(len(set(ids)), 1)
        with self.assertRaises(ValueError):
            self.inject("camera", "surge", "retry-1")
        inc = self.inject()["incident"]
        self.assertEqual(inc["count"], 2)
        events = Store(self.path).timeline(ids[0])["events"]
        self.assertEqual(sum(e["event"] == "executing" for e in events), 1)

    def test_overlapping_rollback(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda scenario: self.inject("camera", scenario)["incident"],
                    ["surge", "unexpected"],
                )
            )
        self.assertTrue(all(inc["state"] == "contained" for inc in responses))
        a, b = responses
        self.store.command("rollback", {"id": a["id"]})
        after = self.store.snapshot()
        cam = next(d for d in after["devices"] if d["id"] == "camera")
        self.assertEqual(cam["policies"], [b["policy"]])
        self.assertEqual(
            self.store.command("rollback", {"id": a["id"]})["state"], "rolled_back"
        )

    def test_failed_verification(self):
        real = probe

        def broken(key, row, leases, conditions):
            result = real(key, row, leases, conditions)
            if leases:
                result["safe"] = False
            return result

        with patch("operations.probe", side_effect=broken):
            inc = self.inject()["incident"]
        self.assertEqual(inc["state"], "human_review")
        events = [e["event"] for e in self.store.timeline(inc["id"])["events"]]
        self.assertIn("verification_failed", events)
        self.assertIn("rolled_back", events)
        self.assertEqual(inc["policy"], "monitor")

    def test_recovery_needs_new_evidence(self):
        inc = self.inject()["incident"]
        blocked = self.store.command("recover", {"id": inc["id"]})
        self.assertEqual(blocked["state"], "human_review")
        self.assertEqual(blocked["policy"], "restrict")
        _recovery_windows(self.store, inc)
        clean = self.store.command("recover", {"id": inc["id"]})
        self.assertEqual(clean["state"], "recovered")
        self.assertTrue(clean["recovery_verification"]["safe"])

    def test_recovery_preserves_containment_for_another_incident(self):
        first = self.inject("camera", "integrity")["incident"]
        second = self.inject("camera", "unexpected")["incident"]
        self.assertEqual(first["policy"], "isolate")
        self.assertEqual(second["policy"], "monitor")
        self.assertIsNone(self.inject("camera", "normal")["incident"])

        self.store.command(
            "remediate", {"id": first["id"], "evidence": "synthetic_cleanup"}
        )
        _clean_observations(self.store, "camera", 3)

        blocked = self.store.command("recover", {"id": first["id"]})
        self.assertEqual(blocked["state"], "human_review")
        self.assertEqual(blocked["policy"], "isolate")
        trace = self.store.timeline(first["id"])["events"]
        self.assertIn(second["id"], trace[-1]["details"]["reason"])
        self.assertEqual(
            self.store.timeline(second["id"])["incident"]["state"], "contained"
        )

        _recovery_windows(self.store, second)
        self.assertEqual(self.store.command("recover", {"id": second["id"]})["state"], "recovered")
        self.assertEqual(
            self.store.command("recover", {"id": first["id"]})["state"], "recovered"
        )

    def test_recovery_restores_lease_if_final_readback_fails(self):
        inc = self.inject()["incident"]
        _recovery_windows(self.store, inc)
        real_verify = self.store.verify

        def failed_after_release(db, run, record, row):
            readback = real_verify(db, run, record, row)
            if not self.store.leases(db, run["id"]):
                readback["safe"] = False
            return readback

        with patch.object(self.store, "verify", side_effect=failed_after_release):
            result = self.store.command("recover", {"id": inc["id"]})
        self.assertEqual(result["state"], "human_review")
        self.assertFalse(result["recovery_verification"]["safe"])
        with self.store.transaction(False) as db:
            self.assertEqual(
                self.store.leases(db, self.store.current(db)["id"]),
                [("sensor", "restrict")],
            )
        events = [e["event"] for e in self.store.timeline(inc["id"])["events"]]
        self.assertIn("recovery_policy_restored", events)
        self.assertNotIn("recovered", events)

    def test_recovery_rejects_replayed_pre_remediation_observation(self):
        inc = self.inject()["incident"]
        self.store.command("remediate", {"id": inc["id"], "evidence": "synthetic_cleanup"})
        self.store.command("replay", {"id": inc["id"]})
        _clean_observations(self.store, inc["device"], 2)
        with self.store.transaction(False) as db:
            run = self.store.current(db)
            current = self.store.get(db, run, inc["id"])
            blocker = self.store.recovery_blocker(db, run, current)
        self.assertIn("non-replayed clean", blocker)

    def test_ambient_floor_is_compared_with_baseline(self):
        baseline = {name: 1.0 for name in (
            "backbone", "medical_monitor", "care_console", "video_monitor",
            "entry_control", "security_console", "climate", "lighting",
        )}
        baseline["climate"] = 0.62
        unchanged = service_safety_delta(baseline, baseline, ["climate"])
        worsened_health = dict(baseline, climate=0.55)
        worsened = service_safety_delta(baseline, worsened_health, ["climate"])
        self.assertTrue(unchanged["relative_safe"])
        self.assertTrue(unchanged["requires_human_review"])
        self.assertFalse(unchanged["absolute_safe"])
        self.assertFalse(worsened["relative_safe"])
        self.assertIn("climate", worsened["response_worsened_violations"])

    def test_temporal_forecasts_are_reproducible_and_do_not_read_truth(self):
        from dataclasses import replace
        from foresight import input_features, predict

        row = observe("sensor", "unexpected", 41, 88)
        incident = TemporalIncident("sensor", row, "restrict", threat_active=True)
        scenario = TemporalScenario(seed=88, incidents=(incident,), family="hidden_dependency")
        false_truth = replace(scenario, incidents=(replace(incident, threat_active=False),), family="benign" )
        self.assertEqual(input_features(scenario, 60), input_features(false_truth, 60))
        first = predict(scenario)
        second = predict(scenario)
        self.assertEqual(first, second)
        self.assertEqual(set(first["horizons"]), {"15", "30", "60"})

    def test_temporal_twin_models_redundant_gateway_failover(self):
        capacities = dict.fromkeys(PROFILES, 1.0)
        capacities["gateway"] = 0.0
        scenario = TemporalScenario(
            seed=12,
            incidents=(TemporalIncident("gateway", observe("gateway", "unexpected", 5, 12), "isolate"),),
            capacities=capacities,
            failover_delay_s=5,
        )
        result = rollout(scenario)
        self.assertGreater(result["horizons"]["15"]["service_health"]["backbone"], 0.0)
        self.assertTrue(any(row["gateway_failover_complete"] for row in result["observations"]))

    def test_joint_planner_bounds_three_distinct_incidents(self):
        from campus import health
        from foresight import evaluate_joint

        devices = ("sensor", "camera", "standby")
        incidents = [
            {
                "id": f"incident-{index}",
                "device": device,
                "latest": observe(device, "unexpected", index + 1, 53),
            }
            for index, device in enumerate(devices)
        ]
        capacities = dict.fromkeys(PROFILES, 1.0)
        plan = evaluate_joint(
            incidents,
            run_seed=53,
            run_id=1,
            tick=3,
            capacities=capacities,
            active_leases=[],
            observed_services=health(capacities),
            current_actions=("monitor",) * 3,
            candidates=("monitor", "restrict"),
            simulation_replicates=1,
        )
        self.assertEqual(plan["candidate_count"], 2)
        self.assertEqual(plan["evaluated_combinations"], 8)
        self.assertEqual(plan["scenario_snapshot"]["incident_devices"], list(devices))
        self.assertEqual(set(plan["candidates"][0]["actions"]), {item["id"] for item in incidents})
        with self.assertRaises(ValueError):
            evaluate_joint(
                incidents[:1] * 4,
                run_seed=53,
                run_id=1,
                tick=3,
                capacities=capacities,
                active_leases=[],
                observed_services=health(capacities),
            )

    def test_joint_response_group_rolls_back_owned_leases_atomically(self):
        from unittest.mock import patch
        import foresight

        first = self.inject("sensor", "unexpected")["incident"]
        second = self.inject("camera", "surge")["incident"]
        ids = sorted((first["id"], second["id"]), reverse=True)
        prior = {first["id"]: "restrict", second["id"]: "rate_limit"}
        self.assertEqual({item["id"]: item["policy"] for item in (first, second)}, prior)

        def plan(incidents, **kwargs):
            names = ["backbone", "medical_monitor", "care_console", "video_monitor", "entry_control", "security_console", "climate", "lighting"]
            predicted = {name: {"predicted": 1.0, "lower_90": 0.9, "upper_90": 1.0, "service_floor": 0.0} for name in names}
            return {
                "model_version": "test",
                "forecast_method": "test",
                "run_seed": 1,
                "run_id": 1,
                "tick": 2,
                "scenario_snapshot": {
                    "incident_ids": [item["id"] for item in incidents],
                    "incident_devices": [item["device"] for item in incidents],
                    "current_actions": [item["selected"] for item in incidents],
                    "active_leases": [],
                    "capacities": dict.fromkeys(PROFILES, 1.0),
                    "observed_services": dict.fromkeys(names, 1.0),
                    "service_history": [],
                    "context": {},
                },
                "baseline": {"mean_services_60s": dict.fromkeys(names, 1.0), "preexisting_violations": [], "replicates": 1},
                "selected": {
                    "actions": {item["id"]: "restrict" for item in incidents},
                    "predicted": {"60": {"services": predicted, "residual_risk": {"predicted": 0.1}}},
                    "simulated_counterfactual": {},
                    "safety": {"relative_safe": True, "absolute_safe": True},
                },
                "evaluated_combinations": 1,
                "planning_replicates": 1,
                "selection_latency_ms": 0.1,
                "candidates": [],
            }

        with patch.object(foresight, "engine", return_value={}), patch.object(
            foresight, "evaluate_joint", side_effect=plan
        ), patch.object(
            foresight,
            "verify_joint",
            return_value={"verified": True, "prediction_disagreement": False},
        ) as verifier:
            applied = self.store.command("joint_apply", {"incident_ids": ids})
            self.assertEqual(applied["state"], "contained")
            self.assertEqual(set(applied["actions"].values()), {"restrict"})
            self.assertEqual(verifier.call_args.kwargs["current_actions"], tuple(prior[owner] for owner in ids))
            group_id = applied["group_id"]
            with self.assertRaisesRegex(ValueError, "overlapping plan"):
                self.store.command("joint_apply", {"incident_ids": ids[:1]})
            rolled_back = self.store.command("joint_rollback", {"group_id": group_id})
        self.assertEqual(rolled_back["state"], "rolled_back")
        with self.store.transaction(False) as db:
            run = self.store.current(db)
            leases = self.store.leases(db, run["id"])
            restored = self.store.get(db, run, second["id"])
        self.assertNotIn("joint_group", restored)
        self.assertTrue(restored["rollback_verification"]["lease_set_restored"])
        self.assertIn("availability", restored["rollback_verification"])
        self.assertEqual(dict((device, action) for device, action in leases), {
            "camera": "rate_limit", "sensor": "restrict"
        })

    def test_joint_preflight_uses_the_verifier_service_floor_contract(self):
        from foresight import _baseline_delta

        def outcome(climate):
            return {"summary": {"minimum_services": {"climate": climate}}}

        result = _baseline_delta([outcome(0.78)], [outcome(0.77)], {"climate"})
        self.assertFalse(result["relative_safe"])
        self.assertTrue(result["requires_human_review"])
        self.assertEqual(result["response_worsened_violations"], ["climate"])

    def test_arena_is_isolated_reproducible_and_keeps_eval_profiles_unenrolled(self):
        from arena import _evaluate_scenario, _scenario_from_json, _scenario_json, generate_scenarios

        before = self.store.snapshot()["run"].copy()
        scenario = generate_scenarios(1, 327, ["normal_traffic_change"])[0]
        with self.assertRaises(ValueError):
            generate_scenarios(0, 327, ["normal_traffic_change"])
        with self.assertRaises(ValueError):
            generate_scenarios(1, 327, [])
        restored = _scenario_from_json(_scenario_json(scenario))
        self.assertEqual(_scenario_json(restored), _scenario_json(scenario))
        self.assertFalse(set(UNSEEN_PROFILES) & set(PROFILES))
        with tempfile.TemporaryDirectory() as directory:
            first = _evaluate_scenario(scenario, isolated_root=Path(directory), replicate_count=1)
            second = _evaluate_scenario(scenario, isolated_root=Path(directory), replicate_count=1)
        self.assertEqual(first["scenario_sha256"], second["scenario_sha256"])
        self.assertEqual(first["detection"], second["detection"])
        after = self.store.snapshot()["run"]
        self.assertEqual((before["id"], before["tick"]), (after["id"], after["tick"]))

    def test_arena_job_replay_and_export_lifecycle(self):
        from datetime import datetime, timezone
        from arena import ArenaJobs, _scenario_json, generate_scenarios

        scenario = generate_scenarios(1, 117, ["normal_traffic_change"])[0]

        def fake_run_suite(**kwargs):
            scenarios = kwargs["replay_scenarios"] or generate_scenarios(
                kwargs["count"], kwargs["seed"], kwargs["families"]
            )
            if kwargs["progress"]:
                kwargs["progress"](len(scenarios), len(scenarios), scenarios[-1].family)
            return {
                "suite": kwargs["suite"],
                "seed": kwargs["seed"],
                "cancelled": False,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "response_comparison": {},
                "detection_study": {},
                "failure_count": 0,
                "cases": [
                    {
                        "scenario_id": item.id,
                        "family": item.family,
                        "seed": item.seed,
                        "scenario": _scenario_json(item),
                        "scenario_sha256": "synthetic-test-digest",
                        "detected_incidents": 0,
                        "strategies": {},
                    }
                    for item in scenarios
                ],
                "runner_failures": [],
            }

        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory, patch(
            "arena.run_suite", side_effect=fake_run_suite
        ):
            manager = ArenaJobs(Path(directory) / "reports")
            first = manager.start("quick", seed=117, count=1, families=[scenario.family])
            deadline = time.monotonic() + 3
            while manager.snapshot(first["id"])["status"] in ("queued", "running"):
                if time.monotonic() >= deadline:
                    self.fail("Arena worker did not finish the test job")
                time.sleep(0.01)
            report = manager.snapshot(first["id"])["result"]
            replay = manager.replay(first["id"], report["cases"][0]["scenario_id"])
            deadline = time.monotonic() + 3
            while manager.snapshot(replay["id"])["status"] in ("queued", "running"):
                if time.monotonic() >= deadline:
                    self.fail("Arena replay worker did not finish")
                time.sleep(0.01)
            replayed = manager.snapshot(replay["id"])["result"]["cases"][0]
            exported, content_type = manager.export(replay["id"], "json")
        self.assertEqual(content_type, "application/json")
        self.assertEqual(replayed["scenario"], _scenario_json(scenario))
        self.assertIn("scenario_sha256", exported)

    def test_temporal_detector_threshold_is_frozen_on_validation(self):
        from arena import evaluate_detection_study

        report = evaluate_detection_study()
        self.assertFalse(report["production_detector_changed"])
        self.assertEqual(
            report["temporal_model"]["threshold_tuned_on"],
            "original validation episodes only",
        )
        self.assertEqual(len(report["split"]["independent_seed_tests"]), 5)
        self.assertEqual(len(report["unseen_profiles"]), 3)

    def test_controls_reset_replay(self):
        inc = self.inject()["incident"]
        result = self.store.command("replay", {"id": inc["id"]})
        self.assertEqual(result["incident"]["telemetry"], inc["telemetry"])
        self.store.command("start", {})
        self.store.advance()
        self.store.command("pause", {})
        before = self.store.snapshot()["run"]["tick"]
        self.store.advance()
        self.assertEqual(self.store.snapshot()["run"]["tick"], before)
        self.store.command("reset", {"seed": 42})
        self.assertEqual(self.store.snapshot()["incidents"], [])
        with self.store.transaction(False) as db:
            self.assertGreater(
                db.execute("SELECT count(*) FROM incidents").fetchone()[0], 0
            )

    def test_api_workflow(self):
        with (
            patch("console_api.store", return_value=self.store),
            TestClient(app) as client,
        ):
            url = "/api/inject"
            headers = {"Idempotency-Key": str(uuid4())}
            self.assertEqual(
                client.post(
                    url,
                    json={"scenario": "normal", "device": "external"},
                    headers=headers,
                ).status_code,
                422,
            )
            response = client.post(
                url,
                json={"scenario": "unexpected", "device": "sensor"},
                headers=headers,
            )
            self.assertEqual(response.status_code, 200, response.text)
            id = response.json()["incident"]["id"]
            self.assertEqual(
                client.get(f"/api/incidents/{id}").json()["events"][-1]["event"],
                "contained",
            )
            remediation = client.post(
                f"/api/incidents/{id}/remediate",
                json={"evidence": "synthetic_cleanup"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(remediation.status_code, 200, remediation.text)
            self.assertEqual(remediation.json()["state"], "contained")
            self.assertIn(
                "simulated_remediation_recorded",
                [event["event"] for event in client.get(f"/api/incidents/{id}").json()["events"]],
            )
            self.assertEqual(
                client.get("/api/snapshot").json()["incidents"][0]["id"], id
            )
            self.assertEqual(client.get("/api/incidents/missing").status_code, 404)
            self.assertEqual(
                client.post(
                    url, json={"scenario": "surge", "device": "camera"}, headers=headers
                ).status_code,
                409,
            )
            families = client.get("/api/arena/families")
            self.assertEqual(families.status_code, 200)
            self.assertGreaterEqual(len(families.json()["families"]), 20)
            self.assertEqual(client.get("/api/arena/jobs/latest").status_code, 404)
            self.assertEqual(
                client.post(
                    "/api/arena/jobs",
                    json={"suite": "quick", "seed": 1, "families": ["not-a-family"]},
                ).status_code,
                422,
            )
            self.assertEqual(
                client.post(
                    "/api/arena/jobs", json={"suite": "quick", "count": 1001}
                ).status_code,
                422,
            )


if __name__ == "__main__":
    unittest.main()
