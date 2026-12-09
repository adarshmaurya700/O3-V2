from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from analyst_identity import Actor
from operations import Store


class AnalystWorkflowTests(unittest.TestCase):
    analyst = Actor("analyst", "analyst")
    lead = Actor("lead", "lead")

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "cases.sqlite"
        self.store = Store(self.path, analyst=True)

    def inject(self, device="camera", family="surge"):
        result = self.store.command("inject", {"device": device, "scenario": family}, actor=self.analyst)
        self.assertIsNotNone(result["incident"])
        return result["incident"]

    def change(self, inc, action, actor=None, **data):
        return self.store.command(
            "case", {"id": inc["id"], "action": action, "version": inc["case"]["version"], **data},
            actor=actor or self.analyst, lead_username=self.lead.username,
        )

    def act(self, ids, plan, actor, operation="joint_apply", request_id=None):
        return self.store.command(
            operation,
            {"incident_ids": ids, "plan_id": plan["plan_id"], "note": "Reviewed laboratory evidence"},
            request_id=request_id, actor=actor,
        )

    def policies(self, device="camera"):
        return next(row["policies"] for row in self.store.snapshot()["devices"] if row["id"] == device)

    def test_handoff_rejection_and_approval_are_attributed_and_persisted(self):
        self.store.command("reset", {"seed": 2027}, actor=self.lead)
        inc = self.inject()
        ids = [inc["id"]]
        self.assertEqual(inc["case"]["status"], "new")
        self.assertEqual(self.policies(), [])
        with self.assertRaises(PermissionError):
            self.store.command("joint_apply", {"incident_ids": ids}, actor=self.analyst)
        with self.assertRaises(PermissionError):
            self.store.command("reset", {"seed": 2027}, actor=self.analyst)

        inc = self.change(inc, "claim")
        inc = self.change(inc, "classify", classification="threat")
        before_note = inc
        inc = self.change(inc, "note", note="Camera exceeded its expected traffic volume")
        with self.assertRaisesRegex(ValueError, "case changed"):
            self.change(before_note, "note", note="Outdated case submission")
        inc = self.change(inc, "escalate", note="Ask the lead to review the proposed control")
        self.assertEqual(inc["case"]["assignee"], self.lead.username)
        self.assertEqual(inc["case"]["status"], "escalated")

        plan = self.store.foresight_plan(ids, self.lead)
        self.assertIsNotNone(plan["selected"])
        with self.assertRaises(PermissionError):
            self.act(ids, plan, self.analyst)
        self.act(ids, plan, self.lead, "joint_reject")
        self.assertEqual(self.policies(), [])
        with self.assertRaisesRegex(ValueError, "fresh response plan"):
            self.act(ids, plan, self.lead)

        plan = self.store.foresight_plan(ids, self.lead)
        key = str(uuid4())
        applied = self.act(ids, plan, self.lead, request_id=key)
        self.assertTrue(applied["verification"]["verified"])
        self.assertEqual(applied, self.act(ids, plan, self.lead, request_id=key))
        self.assertEqual(len(self.policies()), 1)
        with self.assertRaises(PermissionError):
            self.store.command("joint_rollback", {"group_id": applied["group_id"]}, actor=self.analyst)
        rollback = self.store.command("joint_rollback", {"group_id": applied["group_id"]}, actor=self.lead)
        self.assertTrue(rollback["rollback"]["lease_set_restored"])
        self.assertEqual(self.policies(), [])

        inc = self.store.timeline(ids[0])["incident"]
        self.change(inc, "resolve", self.lead, note="Verified the simulated case and released its control")
        restarted = Store(self.path, analyst=True).timeline(ids[0])
        self.assertEqual(restarted["incident"]["case"]["status"], "resolved")
        events = restarted["events"]
        approvals = [event for event in events if event["event"] == "response_approved"]
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0]["details"]["actor"], self.lead.username)
        self.assertIsNotNone(approvals[0]["occurred_at"])
        self.assertTrue(any(event["event"] == "case_resolved" for event in events))

    def test_stale_preview_and_failed_verification_leave_no_control(self):
        self.store.command("reset", {"seed": 2027}, actor=self.lead)
        inc = self.change(self.inject(), "claim")
        inc = self.change(inc, "classify", classification="threat")
        ids = [inc["id"]]
        preview = self.store.foresight_plan(ids, self.analyst)
        self.assertIsNotNone(preview["selected"])
        self.store.command("condition", {"device": "temp", "capacity": 0.99}, actor=self.lead)
        with self.assertRaisesRegex(ValueError, "response context changed"):
            self.act(ids, preview, self.analyst)
        self.assertEqual(self.policies(), [])

        preview = self.store.foresight_plan(ids, self.analyst)
        self.assertIsNotNone(preview["selected"])
        with patch("foresight.verify_joint", return_value={"verified": False}):
            result = self.act(ids, preview, self.analyst)
        self.assertFalse(result["verification"]["verified"])
        timeline = self.store.timeline(inc["id"])
        incident = timeline["incident"]
        self.assertEqual(incident["policy"], "monitor")
        self.assertFalse(incident["lease_active"])
        self.assertEqual(self.policies(), [])
        rollback = next(event for event in timeline["events"] if event["event"] == "rolled_back")
        self.assertFalse(rollback["details"]["restored_previous_lease"])
        group = self.store.response_evidence(inc["id"])["groups"][0]
        self.assertEqual(group["group_id"], result["group_id"])
        self.assertFalse(group["verification"]["verified"])
        self.assertTrue(group["rollback"]["lease_set_restored"])

    def test_joint_action_requires_every_case_to_be_classified_and_owned(self):
        self.store.command("reset", {"seed": 2027}, actor=self.lead)
        camera = self.change(self.inject(), "claim", self.lead)
        light = self.change(self.inject("light", "failures"), "claim", self.lead)
        self.change(camera, "classify", self.lead, classification="threat")
        ids = [camera["id"], light["id"]]
        preview = self.store.foresight_plan(ids, self.lead)
        self.assertEqual(preview["evaluated_combinations"], 25)
        self.assertIsNotNone(preview["selected"])
        with self.assertRaisesRegex(ValueError, "Confirm every case"):
            self.act(ids, preview, self.lead)
        self.assertEqual(self.policies(), [])
        self.assertEqual(self.policies("light"), [])

        self.change(light, "classify", self.lead, classification="threat")
        preview = self.store.foresight_plan(ids, self.lead)
        result = self.act(ids, preview, self.lead)
        self.assertEqual(set(result["actions"]), set(ids))
        if result["verification"]["verified"]:
            self.store.command("joint_rollback", {"group_id": result["group_id"]}, actor=self.lead)
        self.assertEqual(self.policies(), [])
        self.assertEqual(self.policies("light"), [])

    def test_preexisting_audit_rows_get_no_invented_time(self):
        path = self.path.with_name("old.sqlite")
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE audit(seq INTEGER PRIMARY KEY,run INTEGER,incident TEXT,tick INTEGER,event TEXT,details TEXT)")
            db.execute("INSERT INTO audit VALUES(1,1,NULL,0,'old','{}')")
            db.commit()
        migrated = Store(path, analyst=True).snapshot()
        self.assertIsNone(migrated["audit"][0]["occurred_at"])


if __name__ == "__main__":
    unittest.main()
