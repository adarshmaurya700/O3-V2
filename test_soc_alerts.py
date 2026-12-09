"""Exercise persisted alerts through the authenticated local console API."""

from contextlib import closing, contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

import console_api
from deployment_access import configure_demo_access
from local_runtime import runtime_root
from operations import Store
from telemetry import observe


class SocAlertTests(unittest.TestCase):
    origin = "https://alerts.example.test"
    analyst = ("campus-analyst", "fixture-analyst-password")
    lead = ("campus-lead", "fixture-lead-password")

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory(dir=runtime_root())))
        self.path = directory / "campus.sqlite"
        self.frontend = directory / "index.html"
        self.frontend.touch()
        self.enterContext(patch.dict("os.environ", {
            "O3V2_ANALYST_WORKFLOW": "1",
            "O3V2_ANALYST_USER": self.analyst[0],
            "O3V2_ANALYST_PASSWORD": self.analyst[1],
            "O3V2_LEAD_USER": self.lead[0],
            "O3V2_LEAD_PASSWORD": self.lead[1],
            "O3V2_PUBLIC_ORIGIN": self.origin,
            "O3V2_DB": str(self.path),
            "O3V2_SESSION_KEY": "fixture-only-signing-key-at-least-32-bytes",
        }, clear=True))

    @contextmanager
    def console(self):
        store = Store(self.path, analyst=True)
        app = FastAPI()
        app.include_router(console_api.router)
        configure_demo_access(app, self.frontend)
        with patch.object(console_api, "store", return_value=store):
            with TestClient(app, base_url=self.origin) as client:
                yield client

    def read(self, client, path, **params):
        response = client.get(path, params=params, auth=self.analyst)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def post(self, client, path, data, *, request_id=None, auth=None, status=200):
        response = client.post(path, json=data, auth=auth or self.analyst, headers={
            "Origin": self.origin,
            "Idempotency-Key": request_id or str(uuid4()),
        })
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def inject(self, client, scenario="surge", **kwargs):
        return self.post(client, "/api/inject", {"device": "camera", "scenario": scenario}, **kwargs)

    def investigate_gateway(self, client, backup_scenario):
        run = self.read(client, "/api/snapshot")["run"]["id"]
        gateway = self.post(client, "/api/inject", {"device": "gateway", "scenario": "integrity"})
        case_url = "/api/incidents/" + gateway["incident"]["id"]
        body = {"run_id": run}
        self.post(client, case_url + "/investigate", body, status=403)
        claim = self.post(client, case_url + "/case", {"action": "claim", "version": 0})
        backup = self.post(client, "/api/inject", {"device": "standby", "scenario": backup_scenario})
        self.post(client, case_url + "/investigate", body, auth=self.lead, status=403)
        request_id = str(uuid4())
        result = self.post(client, case_url + "/investigate", body, request_id=request_id)
        case = self.read(client, case_url)
        self.assertEqual(self.post(client, case_url + "/investigate", body, request_id=request_id), result)
        self.assertEqual(self.read(client, case_url), case)
        self.assertEqual(case["incident"]["case"], claim["case"])
        self.assertEqual(result["run_id"], run)
        self.assertEqual(result["incident_id"], gateway["incident"]["id"])
        self.assertNotIn("plan_id", result["preview"])
        self.post(client, "/api/foresight/apply", {"incident_ids": result["incident_ids"]}, status=403)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM leases").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM case_plans").fetchone()[0], 0)
        return gateway, backup, result, case

    def test_gateway_investigation_keeps_scope_for_clear_backup_evidence(self):
        with self.console() as client:
            gateway, backup, result, case = self.investigate_gateway(client, "normal")
            self.assertIsNone(backup["incident"])
            self.assertEqual(result["incident_ids"], [gateway["incident"]["id"]])
            self.assertEqual(result["preview"]["scenario_snapshot"]["incident_ids"], result["incident_ids"])
            steps = {event["details"]["stage"]: event["details"] for event in case["events"]
                     if event["event"] == "investigation_step"}
            self.assertNotIn("plan_revision", steps)
            evidence = steps["backup_observation"]["evidence"][0]
            self.assertEqual((evidence["sample_id"], evidence["flagged"]), (backup["sample"], False))
            self.assertIsNone(evidence["alert_id"])

    def test_gateway_investigation_revises_scope_for_flagged_backup_evidence(self):
        with self.console() as client:
            gateway, backup, result, case = self.investigate_gateway(client, "integrity")
            self.assertEqual(result["incident_ids"], [gateway["incident"]["id"], backup["incident"]["id"]])
            self.assertEqual(result["preview"]["scenario_snapshot"]["incident_ids"], result["incident_ids"])
            steps = [event["details"] for event in case["events"] if event["event"] == "investigation_step"]
            revision = next(step for step in steps if step["stage"] == "plan_revision")
            preview = next(step for step in steps if step["stage"] == "horizon_preview")
            self.assertLess(steps.index(revision), steps.index(preview))
            self.assertEqual(revision["incident_ids"], result["incident_ids"])
            alert = self.read(client, "/api/alerts", device="standby")[0]
            evidence = next(item for item in revision["evidence"] if item["kind"] == "observation")
            self.assertEqual((evidence["sample_id"], evidence["alert_id"], evidence["flagged"]),
                             (backup["sample"], alert["id"], True))
        with self.console() as reopened:
            archived_steps = [event["details"] for event in self.read(reopened, "/api/incidents/" + result["incident_id"])["events"]
                              if event["event"] == "investigation_step"]
            self.assertEqual(archived_steps, steps)

    def test_gateway_investigation_revises_the_same_case_when_new_evidence_arrives(self):
        with self.console() as client:
            gateway, clear, initial, _ = self.investigate_gateway(client, "normal")
            incident_id = gateway["incident"]["id"]
            case_url = "/api/incidents/" + incident_id
            flagged = self.post(client, "/api/inject", {"device": "standby", "scenario": "integrity"})
            revised = self.post(client, case_url + "/investigate", {"run_id": initial["run_id"]})
            self.assertEqual(initial["incident_ids"], [incident_id])
            self.assertEqual(revised["incident_ids"], [incident_id, flagged["incident"]["id"]])
            old_checks = [step["stage"] for step in initial["steps"]]
            self.assertNotIn("plan_revision", old_checks)
            trigger = next(step for step in revised["steps"] if step["stage"] == "plan_revision")
            self.assertEqual(trigger["evidence"][0]["sample_id"], flagged["sample"])
            self.assertNotEqual(trigger["evidence"][0]["sample_id"], clear["sample"])
            self.assertNotIn("plan_id", revised["preview"])
            history = self.read(client, case_url)["events"]
            self.assertEqual({row["details"]["investigation_id"] for row in history if row["event"] == "investigation_step"},
                             {initial["id"], revised["id"]})
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM leases").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM case_plans").fetchone()[0], 0)

    def test_gateway_investigation_requests_evidence_and_preserves_archived_case(self):
        with self.console() as client:
            run = self.read(client, "/api/snapshot")["run"]["id"]
            gateway = self.post(client, "/api/inject", {"device": "gateway", "scenario": "integrity"})
            case_url = "/api/incidents/" + gateway["incident"]["id"]
            self.post(client, case_url + "/case", {"action": "claim", "version": 0})
            result = self.post(client, case_url + "/investigate", {"run_id": run})
            self.assertEqual(result["state"], "insufficient_evidence")
            self.assertIsNone(result["preview"])
            self.assertEqual(result["steps"][-1]["stage"], "conclusion")
            history = self.read(client, case_url)
            self.post(client, "/api/reset", {"seed": 2028}, auth=self.lead)
            self.post(client, case_url + "/investigate", {"run_id": run}, status=409)
            self.assertEqual(self.read(client, case_url, run=run), history)

    def test_two_observations_have_distinct_alerts_and_one_case_after_restart(self):
        key = str(uuid4())
        with self.console() as client:
            first = self.inject(client, request_id=key)
            second = self.inject(client)
            quiet = self.inject(client, "normal")
            self.assertIsNone(quiet["incident"])
            self.assertEqual(first["incident"]["id"], second["incident"]["id"])
            self.assertEqual(second["incident"]["count"], 2)
            self.assertNotEqual(first["sample"], second["sample"])
            self.assertEqual(self.inject(client, request_id=key), first)

            alerts = self.read(client, "/api/alerts")
            self.assertEqual(len(alerts), 2)
            self.assertEqual(len({row["id"] for row in alerts}), 2)
            self.assertEqual({row["sample_id"] for row in alerts}, {first["sample"], second["sample"]})
            self.assertEqual({row["incident_id"] for row in alerts}, {first["incident"]["id"]})
            self.assertEqual({row["status"] for row in alerts}, {"new"})
            self.assertEqual(len(self.read(client, "/api/telemetry", device="camera")), 3)

            case = self.read(client, "/api/incidents/" + first["incident"]["id"])["incident"]
            self.assertEqual(case["case"]["status"], "new")
            self.assertEqual(case["case"]["classification"], "unclassified")
            self.assertEqual(case["state"], "human_review")
            self.assertFalse(case.get("lease_active"))
            one = self.read(client, "/api/alerts", limit=1)
            self.assertEqual(len(one), 1)
            self.assertEqual(len(self.read(client, "/api/alerts", after=one[0]["seq"])), 1)
            self.assertEqual(self.read(client, "/api/alerts", q="Abnormal traffic volume"), alerts)
            self.assertEqual(self.read(client, "/api/alerts", q="Unknown appliance"), [])

        # A fresh Store and FastAPI router resolve exactly the persisted IDs and source windows.
        with self.console() as restarted:
            self.assertEqual(self.read(restarted, "/api/alerts"), alerts)
            self.assertEqual(self.inject(restarted, request_id=key), first)
            self.assertEqual(self.read(restarted, "/api/alerts"), alerts)
            self.assertEqual(len(self.read(restarted, "/api/telemetry", device="camera")), 3)
            observations = {item["sample"]: item["incident"] for item in (first, second)}
            for alert in alerts:
                detail = self.read(restarted, "/api/alerts/" + alert["id"])
                self.assertEqual(detail["alert"], alert)
                self.assertEqual(detail["sample"]["id"], alert["sample_id"])
                self.assertEqual(detail["sample"]["device"], alert["device"])
                self.assertEqual(detail["sample"]["time"], alert["event_time"])
                self.assertEqual(detail["sample"]["received_at"], alert["received_at"])
                self.assertEqual(alert["detection"], observations[alert["sample_id"]]["detection"])
                self.assertIsNotNone(datetime.fromisoformat(alert["created_at"]).utcoffset())
                self.assertEqual(alert["run"], 1)

    def test_alert_reads_require_sign_in_and_do_not_relax_case_approval(self):
        with self.console() as client:
            incident = self.inject(client)["incident"]
            incident_id = incident["id"]
            case_url = "/api/incidents/" + incident_id + "/case"
            alert = self.read(client, "/api/alerts")[0]
            with TestClient(client.app, base_url=self.origin) as anonymous:
                self.assertEqual(anonymous.get("/api/alerts").status_code, 401)
                self.assertEqual(anonymous.get("/api/alerts/" + alert["id"]).status_code, 401)

            claimed = self.post(client, case_url, {"action": "claim", "version": 0})
            self.post(client, case_url, {
                "action": "classify", "version": claimed["case"]["version"], "classification": "threat",
            }, auth=self.lead, status=403)
            self.post(client, case_url, {
                "action": "classify", "version": claimed["case"]["version"], "classification": "threat",
            })
            preview = self.post(client, "/api/foresight/plan", {"incident_ids": [incident_id]}, auth=self.lead)
            self.post(client, "/api/foresight/apply", {
                "incident_ids": [incident_id], "plan_id": preview["plan_id"], "note": "Permission regression test",
            }, auth=self.lead, status=403)
            self.assertEqual(self.read(client, "/api/alerts/" + alert["id"])["alert"], alert)
            case = self.read(client, "/api/incidents/" + incident_id)["incident"]
            self.assertEqual(case["case"]["classification"], "threat")
            self.assertFalse(case.get("lease_active"))

    def test_legacy_case_and_sample_links_survive_additive_migration(self):
        row = observe("camera", "surge", 1, 2027)
        case = {
            "id": "legacy-case", "device": "camera", "kind": "volume", "state": "human_review",
            "sample": 1, "last_sample": 1, "latest": row, "telemetry": row, "count": 1,
            "case": {"status": "new", "assignee": None, "classification": "unclassified", "version": 0},
        }
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE runs(id INTEGER PRIMARY KEY, seed INTEGER, tick INTEGER DEFAULT 0,
                                  running INTEGER DEFAULT 0, conditions TEXT DEFAULT '{}');
                CREATE TABLE samples(id INTEGER PRIMARY KEY, run INTEGER, tick INTEGER, device TEXT,
                                     scenario TEXT, body TEXT, flagged INTEGER);
                CREATE TABLE incidents(id TEXT PRIMARY KEY, run INTEGER, device TEXT, kind TEXT,
                                       status TEXT, body TEXT);
                INSERT INTO runs(id, seed, tick) VALUES(1, 2027, 1);
            """)
            db.execute("INSERT INTO samples VALUES(1,1,1,'camera','surge',?,1)", (json.dumps(row),))
            db.execute("""INSERT INTO incidents VALUES('legacy-case',1,'camera','volume','human_review',?)""",
                       (json.dumps(case),))
            db.commit()

        with self.console() as migrated:
            self.assertEqual(self.read(migrated, "/api/incidents/legacy-case")["incident"], case)
            sample = self.read(migrated, "/api/telemetry")[0]
            self.assertEqual(sample["id"], case["sample"])
            self.assertIsNone(sample["received_at"])
            self.assertEqual(self.read(migrated, "/api/alerts"), [])
            next_sample = self.inject(migrated)
            self.assertEqual(next_sample["incident"]["id"], case["id"])
            alert = self.read(migrated, "/api/alerts")[0]
            self.assertEqual(alert["incident_id"], case["id"])
            self.assertEqual(alert["sample_id"], next_sample["sample"])

    def test_archived_search_filters_before_paging_and_keeps_source_links(self):
        with self.console() as client:
            archived_run = self.read(client, "/api/runs")[0]["id"]
            first = self.inject(client)
            second = self.post(client, "/api/inject", {"device": "sensor", "scenario": "failures"})
            case_id = second["incident"]["id"]
            case_url = "/api/incidents/" + case_id
            claimed = self.post(client, case_url + "/case", {"action": "claim", "version": 0})
            note = "Historical fixture timeline marker"
            self.post(client, case_url + "/case", {
                "action": "note", "version": claimed["case"]["version"], "note": note,
            })
            current_run = self.post(client, "/api/reset", {"seed": 2028}, auth=self.lead)["id"]
            current_case = self.inject(client)["incident"]["id"]
            runs = self.read(client, "/api/runs")
            self.assertEqual([(row["id"], row["current"]) for row in runs], [(current_run, True), (archived_run, False)])
            self.assertEqual([row["incident_id"] for row in self.read(client, "/api/alerts")], [current_case])

            for path, cursor_key, identity, target, filters in (
                ("/api/alerts", "seq", "incident_id", case_id, {"q": case_id, "device": "sensor"}),
                ("/api/incidents", "seq", "id", case_id, {"q": case_id, "sort": "oldest", "owner": "mine"}),
                ("/api/telemetry", "id", "id", second["sample"], {"q": "sensor", "flagged": "true"}),
                ("/api/audit", "seq", "incident", case_id, {"q": note}),
            ):
                with self.subTest(path=path):
                    sort = {"sort": "oldest"} if path == "/api/incidents" else {}
                    page_one = self.read(client, path, run=archived_run, limit=1, **sort)[0]
                    page_two = self.read(client, path, run=archived_run, after=page_one[cursor_key], limit=1, **sort)[0]
                    self.assertNotEqual(page_one[cursor_key], page_two[cursor_key])
                    self.assertNotEqual(page_one[identity], target)
                    hits = self.read(client, path, run=archived_run, limit=1, **filters)
                    self.assertEqual([row[identity] for row in hits], [target])

            alerts = self.read(client, "/api/alerts", run=archived_run, incident_id=case_id)
            alert_url = "/api/alerts/" + alerts[0]["id"]
            evidence = self.read(client, alert_url, run=archived_run)
            closed_case = self.read(client, case_url, run=archived_run)
            action = self.read(client, "/api/audit", run=archived_run, q=note)[0]
            self.assertEqual(evidence["sample"]["id"], second["sample"])
            self.assertNotEqual(evidence["sample"]["id"], first["sample"])
            self.assertEqual(evidence["alert"]["event_time"], evidence["sample"]["time"])
            self.assertEqual(evidence["alert"]["received_at"], evidence["sample"]["received_at"])
            self.assertEqual(closed_case["incident"]["received_at"], evidence["sample"]["received_at"])
            self.assertIn(action, closed_case["events"])
            self.assertGreaterEqual(datetime.fromisoformat(action["occurred_at"]), datetime.fromisoformat(evidence["sample"]["received_at"]))
            self.assertEqual(client.get(alert_url, params={"run": current_run}, auth=self.analyst).status_code, 404)
            self.assertEqual(client.get(case_url, params={"run": current_run}, auth=self.analyst).status_code, 404)
            self.assertEqual(client.get("/api/audit", params={"run": 99}, auth=self.analyst).status_code, 404)
            with TestClient(client.app, base_url=self.origin) as anonymous:
                self.assertEqual(anonymous.get("/api/runs").status_code, 401)
                self.assertEqual(anonymous.get(alert_url, params={"run": archived_run}).status_code, 401)
            self.post(client, case_url + "/case", {"action": "note", "version": 2, "note": "Rejected update"}, status=404)
            self.post(client, case_url + "/replay", {}, status=404)
            self.assertEqual(self.read(client, case_url, run=archived_run), closed_case)

    def test_archived_response_evidence_keeps_exact_approved_plan_after_rollback(self):
        with self.console() as client:
            run = self.read(client, "/api/snapshot")["run"]["id"]
            inc = self.inject(client)["incident"]
            case_path = "/api/incidents/" + inc["id"]
            path = case_path + "/response-evidence"
            claimed = self.post(client, case_path + "/case", {"action": "claim", "version": 0})
            classified = self.post(client, case_path + "/case", {
                "action": "classify", "version": claimed["case"]["version"], "classification": "threat",
            })
            request = {"incident_ids": [inc["id"]]}
            preview = self.post(client, "/api/foresight/plan", request)
            self.assertEqual(self.read(client, path), {"groups": []})
            applied = self.post(client, "/api/foresight/apply", request | {
                "plan_id": preview["plan_id"], "note": "Archived response evidence fixture",
            })
            group_id = applied["group_id"]
            rollback = self.post(client, "/api/foresight/groups/" + group_id + "/rollback", {})
            self.assertTrue(rollback["rollback"]["lease_set_restored"])
            self.assertIsNone(self.read(client, case_path)["incident"].get("joint_group"))
            self.post(client, "/api/reset", {"seed": 2028}, auth=self.lead)

        with self.console() as restarted:
            self.assertEqual(restarted.get(path, auth=self.analyst).status_code, 404)
            with TestClient(restarted.app, base_url=self.origin) as anonymous:
                self.assertEqual(anonymous.get(path, params={"run": run}).status_code, 401)
            groups = self.read(restarted, path, run=run)["groups"]
            self.assertEqual(len(groups), 1)
            group = groups[0]
            self.assertEqual((group["group_id"], group["state"]), (group_id, "rolled_back"))
            self.assertEqual(group["verification"], applied["verification"])
            self.assertEqual(group["rollback"], rollback["rollback"])
            approval = group["approval"]
            self.assertEqual(approval["plan"], preview)
            self.assertEqual(approval["plan_id"], preview["plan_id"])
            self.assertEqual(approval["actor"], self.analyst[0])
            self.assertEqual(approval["cases"], [{
                "id": inc["id"], "device": inc["device"], "sample_id": inc["last_sample"],
                "case_version": classified["case"]["version"],
            }])
            events = self.read(restarted, case_path, run=run)["events"]
            recorded = next(event for event in events if event["event"] == "response_approved")
            self.assertEqual(recorded["occurred_at"], approval["approved_at"])
            self.assertEqual(recorded["details"]["group_id"], group_id)

            with closing(sqlite3.connect(self.path)) as db:
                db.execute("UPDATE response_groups SET body=json_remove(body,'$.approval') WHERE id=?", (group_id,))
                db.commit()
            legacy = self.read(restarted, path, run=run)["groups"][0]
            self.assertIsNone(legacy["approval"])
            self.assertEqual(legacy["verification"], applied["verification"])
