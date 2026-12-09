"""Local Interlock checks through the existing Horizon approval and rollback paths."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from analyst_identity import Actor
from foresight import verify_joint
from local_runtime import runtime_root
from operations import InterlockRefusal, Store, pack


class InterlockTests(unittest.TestCase):
    lead = Actor("interlock-lead", "lead")
    analyst = Actor("interlock-analyst", "analyst")

    def setUp(self):
        directory = TemporaryDirectory(dir=runtime_root())
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "interlock.sqlite"
        self.store = Store(self.path, analyst=True)

    def start_case(self, device, scenario):
        observed = self.store.command(
            "inject", {"device": device, "scenario": scenario}, actor=self.lead,
        )["incident"]
        self.assertIsNotNone(observed)
        case_id = observed["id"]
        claimed = self.store.command("case", {
            "id": case_id, "action": "claim", "version": observed["case"]["version"],
        }, actor=self.lead)
        self.store.command("case", {
            "id": case_id, "action": "classify", "version": claimed["case"]["version"],
            "classification": "threat",
        }, actor=self.lead)
        return case_id

    def plan(self, case_id, action):
        preview = self.store.foresight_plan([case_id], self.lead)
        self.assertIsNotNone(preview["selected"], preview["rejection_reasons"])
        self.assertEqual(preview["selected"]["actions"], {case_id: action})
        return preview

    def approve(self, case_id, preview, *, actor=None, request_id=None):
        return self.store.command("joint_apply", {
            "incident_ids": [case_id], "plan_id": preview["plan_id"],
            "note": "Reviewed current simulated case evidence",
        }, request_id=request_id, actor=actor or self.lead)

    def policies(self):
        return {row["id"]: row["policies"] for row in self.store.snapshot()["devices"] if row["policies"]}

    def decision(self, case_id, preview, stage):
        matches = [event for event in self.store.timeline(case_id)["events"]
                   if event["event"] == "interlock_decision"
                   and event["details"]["stage"] == stage
                   and event["details"]["plan_id"] == preview["plan_id"]]
        self.assertEqual(len(matches), 1)
        self.assertIsNotNone(matches[0]["occurred_at"])
        self.assertTrue(matches[0]["details"]["reason"])
        self.assertEqual(matches[0]["details"]["actor"], self.lead.username)
        return matches[0]

    def test_safe_plan_is_allowed_then_verified(self):
        self.store.command("reset", {"seed": 2027}, actor=self.lead)
        case_id = self.start_case("camera", "surge")
        preview = self.plan(case_id, "rate_limit")
        with self.assertRaises(PermissionError):
            self.approve(case_id, preview, actor=self.analyst)
        self.assertEqual(self.policies(), {})
        self.assertFalse(any(event["event"] == "interlock_decision"
                             for event in self.store.timeline(case_id)["events"]))

        request = str(uuid4())
        result = self.approve(case_id, preview, request_id=request)
        self.assertTrue(result["verification"]["verified"])
        self.assertEqual(result["verification"]["source"], "independent synthetic temporal verification")
        self.assertEqual(self.policies(), {"camera": ["rate_limit"]})
        self.assertEqual(self.approve(case_id, preview, request_id=request), result)
        gate = self.decision(case_id, preview, "preflight")
        self.assertEqual((gate["details"]["outcome"], gate["details"]["check"]), ("allowed", "preflight_passed"))
        independent = self.decision(case_id, preview, "verification")
        self.assertIn(independent["details"]["outcome"], ("verified", "review"))
        self.assertEqual(independent["details"]["check"], "independent_verification")
        history = self.store.timeline(case_id)["events"]
        selected = next(event for event in history if event["event"] == "joint_response_selected")
        self.assertLess(gate["seq"], selected["seq"])
        self.assertLess(selected["seq"], independent["seq"])

    def test_individually_feasible_gateway_actions_conflict_on_shared_backbone(self):
        self.store.command("reset", {"seed": 3}, actor=self.lead)
        primary = self.start_case("gateway", "surge")
        backup = self.start_case("standby", "surge")
        primary_preview = self.plan(primary, "partial")
        backup_preview = self.plan(backup, "partial")
        self.assertTrue(self.approve(primary, primary_preview)["verification"]["verified"])
        self.assertEqual(self.policies(), {"gateway": ["partial"]})

        with self.assertRaises(InterlockRefusal) as refusal:
            self.approve(backup, backup_preview)
        event = self.decision(backup, backup_preview, "preflight")
        self.assertEqual(event["details"]["outcome"], "blocked")
        self.assertEqual(event["details"]["check"], "combined_service_limits")
        self.assertEqual(refusal.exception.decision, event["details"])
        evidence = event["details"]["evidence"]
        service = evidence["service_limits"]["backbone"]
        self.assertGreaterEqual(service["before"], service["floor"])
        self.assertLess(service["combined"], service["floor"])
        self.assertTrue(any(action["incident_id"] == primary and "backbone" in action["services"]
                            for action in evidence["overlapping_actions"]))
        self.assertEqual(self.policies(), {"gateway": ["partial"]})
        self.assertEqual(self.store.timeline(backup)["incident"]["state"], "human_review")

    def test_backup_loss_blocks_reviewed_plan_and_requires_fresh_approval(self):
        self.store.command("reset", {"seed": 2027}, actor=self.lead)
        case_id = self.start_case("gateway", "surge")
        preview = self.plan(case_id, "partial")
        preflight = self.store._interlock_preflight

        def lose_backup(db, run, ids, incidents, approved, overlap):
            # The gateway's approval has been authenticated and matched to the
            # saved plan at this point. Lose the supporting device before the
            # real Interlock evaluates the proposed control.
            self.assertEqual(approved["plan"]["plan_id"], preview["plan_id"])
            conditions = json.loads(run["conditions"])
            self.assertEqual(conditions.get("standby", 1), 1)
            run["conditions"] = pack(conditions | {"standby": 0})
            db.execute("UPDATE runs SET conditions=? WHERE id=?", (run["conditions"], run["id"]))
            return preflight(db, run, ids, incidents, approved, overlap)

        with patch.object(self.store, "_interlock_preflight", side_effect=lose_backup):
            with self.assertRaises(InterlockRefusal) as refusal:
                self.approve(case_id, preview)
        event = self.decision(case_id, preview, "preflight")
        self.assertEqual((event["details"]["outcome"], event["details"]["check"]), ("blocked", "device_state"))
        self.assertEqual(refusal.exception.decision, event["details"])
        change = next(item for item in event["details"]["evidence"]["device_changes"]
                      if item["device"] == "standby")
        self.assertEqual((change["before"], change["after"]), (1, 0))
        self.assertIn("backbone", change["services"])
        self.assertEqual(self.policies(), {})
        self.assertEqual(self.store.timeline(case_id)["incident"]["state"], "human_review")

        self.store.command("condition", {"device": "standby", "capacity": 1}, actor=self.lead)
        revised = self.plan(case_id, "partial")
        self.assertNotEqual(revised["plan_id"], preview["plan_id"])
        with self.assertRaisesRegex(ValueError, "fresh response plan"):
            self.approve(case_id, preview)
        self.assertEqual(self.policies(), {})
        result = self.approve(case_id, revised)
        self.assertTrue(result["verification"]["verified"])
        self.assertEqual(self.policies(), {"gateway": ["partial"]})

    def test_independent_readback_fault_rolls_back_only_new_control(self):
        self.store.command("reset", {"seed": 2027}, actor=self.lead)
        camera = self.start_case("camera", "surge")
        self.assertTrue(self.approve(camera, self.plan(camera, "rate_limit"))["verification"]["verified"])
        case_id = self.start_case("light", "failures")
        preview = self.plan(case_id, "isolate")
        before = self.policies()

        def verify_fault(*args, **kwargs):
            # Only the independent readback loses control effectiveness. Forecast
            # and execution still use the actual seeded simulator and saved plan.
            kwargs["context"] = dict(kwargs["context"] or {}, response_effectiveness=0.0)
            return verify_joint(*args, **kwargs)

        with patch("foresight.verify_joint", side_effect=verify_fault):
            result = self.approve(case_id, preview)
        self.assertFalse(result["verification"]["verified"])
        self.assertFalse(result["verification"]["risk_budget_safe"])
        self.assertEqual(self.policies(), before)
        self.assertEqual(before, {"camera": ["rate_limit"]})

        self.store = Store(self.path, analyst=True)
        gate = self.decision(case_id, preview, "preflight")
        self.assertEqual(gate["details"]["outcome"], "allowed")
        outcome = self.decision(case_id, preview, "verification")["details"]
        self.assertEqual((outcome["outcome"], outcome["check"]), ("rolled_back", "independent_verification"))
        self.assertEqual(outcome["group_id"], result["group_id"])
        group = self.store.response_evidence(case_id)["groups"][0]
        self.assertEqual(group["verification"], result["verification"])
        self.assertTrue(group["rollback"]["lease_set_restored"])
        self.assertEqual(self.store.timeline(case_id)["incident"]["state"], "human_review")
