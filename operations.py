"""Transactional SQLite incident workflow. Each incident owns its reversible policy lease."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from analyst_cases import actor_details, case_state, decision_note, require_owner, update_case
from campus import (
    compare,
    downstream,
    playbook,
    priority,
    probe,
    service_safety_delta,
    signature,
)
from detection import detector
from response_interlock import current_effects, dependencies
from telemetry import EPOCH, PROFILES, SCENARIOS, WINDOW, observe

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, seed INTEGER, tick INTEGER DEFAULT 0, running INTEGER DEFAULT 0, conditions TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS samples(id INTEGER PRIMARY KEY, run INTEGER, tick INTEGER, device TEXT, scenario TEXT, body TEXT, flagged INTEGER, received_at TEXT, replayed_from INTEGER);
CREATE INDEX IF NOT EXISTS device_samples ON samples(run,device,id);
CREATE INDEX IF NOT EXISTS samples_by_run ON samples(run,id);
CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY, run INTEGER, device TEXT, kind TEXT, status TEXT, body TEXT);
CREATE INDEX IF NOT EXISTS related ON incidents(run,device,kind,status);
CREATE INDEX IF NOT EXISTS incidents_by_run ON incidents(run);
CREATE TABLE IF NOT EXISTS leases(owner TEXT PRIMARY KEY,run INTEGER, device TEXT, action TEXT);
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY,run INTEGER,incident TEXT,tick INTEGER,event TEXT,details TEXT,occurred_at TEXT);
CREATE INDEX IF NOT EXISTS incident_audit ON audit(incident,seq);
CREATE INDEX IF NOT EXISTS audit_by_run ON audit(run,seq);
CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,payload TEXT,result TEXT);
CREATE TABLE IF NOT EXISTS response_groups(id TEXT PRIMARY KEY,run INTEGER,state TEXT,body TEXT,created_tick INTEGER);
CREATE TABLE IF NOT EXISTS response_group_members(group_id TEXT,owner TEXT,action TEXT,PRIMARY KEY(group_id,owner));
CREATE INDEX IF NOT EXISTS response_groups_by_case ON response_group_members(owner,group_id);
CREATE TABLE IF NOT EXISTS case_plans(id TEXT PRIMARY KEY,run INTEGER,actor TEXT,incident_ids TEXT,body TEXT,UNIQUE(run,actor,incident_ids));
"""
ALERT_SCHEMA_VERSION = 1
ALERT_MIGRATION = (
    """CREATE TABLE alerts(
        seq INTEGER PRIMARY KEY,
        id TEXT NOT NULL UNIQUE,
        run INTEGER NOT NULL REFERENCES runs(id),
        sample_id INTEGER NOT NULL UNIQUE REFERENCES samples(id),
        incident_id TEXT NOT NULL REFERENCES incidents(id),
        device TEXT NOT NULL,
        category TEXT NOT NULL,
        severity TEXT NOT NULL,
        reason TEXT NOT NULL,
        detection TEXT NOT NULL,
        event_time TEXT NOT NULL,
        received_at TEXT,
        status TEXT NOT NULL DEFAULT 'new',
        disposition TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX alerts_by_run ON alerts(run,seq)",
    "CREATE INDEX alerts_by_case ON alerts(run,incident_id,seq)",
    "CREATE INDEX alerts_by_device ON alerts(run,device,seq)",
)
RECOVERY_CLEAN_WINDOWS = 3
RECOVERY_CLEAN_DWELL_SECONDS = 10
REMEDIATION_TYPES = {
    "synthetic_cleanup",
    "credential_rotation",
    "firmware_restored",
}
TRANSITIONS = {
    "new": {"detected"},
    "detected": {"triaged"},
    "triaged": {"response_selected", "human_review"},
    "response_selected": {"executing"},
    "executing": {"verifying"},
    "verifying": {"contained", "verification_failed"},
    "verification_failed": {"rolled_back"},
    "contained": {"recovered", "rolled_back", "verification_failed", "human_review"},
    "rolled_back": {"human_review"},
    "human_review": {"contained", "rolled_back", "recovered", "verification_failed"},
}


def pack(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False)


class InterlockRefusal(ValueError):
    def __init__(self, decision):
        super().__init__(decision["reason"])
        self.decision = decision


class Store:
    def __init__(self, path, *, analyst=False):
        self.path = Path(path)
        self.analyst = analyst
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            # Execute the DDL within BEGIN IMMEDIATE. executescript commits first.
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            columns = {
                row["name"] for row in db.execute("PRAGMA table_info(samples)")
            }
            if "received_at" not in columns:
                db.execute("ALTER TABLE samples ADD COLUMN received_at TEXT")
            if "replayed_from" not in columns:
                db.execute("ALTER TABLE samples ADD COLUMN replayed_from INTEGER")
            if "occurred_at" not in {row["name"] for row in db.execute("PRAGMA table_info(audit)")}:
                db.execute("ALTER TABLE audit ADD COLUMN occurred_at TEXT")
            db.execute("INSERT OR IGNORE INTO runs(id,seed) VALUES(1,2027)")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in ALERT_MIGRATION:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {ALERT_SCHEMA_VERSION}")
            elif version != ALERT_SCHEMA_VERSION:
                raise RuntimeError("This database uses an unsupported O3 V2 schema version")

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.path, timeout=25, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def current(db):
        return dict(
            db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        )

    @staticmethod
    def leases(db, run, exclude=()):
        if exclude:
            placeholders = ",".join("?" for _ in exclude)
            query = (
                "SELECT device,action FROM leases WHERE run=? AND owner NOT IN ("
                + placeholders
                + ") ORDER BY owner"
            )
            params = (run, *exclude)
        else:
            query = "SELECT device,action FROM leases WHERE run=? ORDER BY owner"
            params = (run,)
        return [
            tuple(r)
            for r in db.execute(query, params)
        ]

    def log(self, db, run, incident, event, details, *, occurred_at=None):
        if occurred_at is None and self.analyst:
            occurred_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        db.execute(
            "INSERT INTO audit(run,incident,tick,event,details,occurred_at) VALUES(?,?,?,?,?,?)",
            (run["id"], incident, run["tick"], event, pack(details), occurred_at),
        )

    def transition(self, db, run, inc, status, **details):
        if status not in TRANSITIONS[inc["state"]]:
            raise ValueError(f"Invalid state transition {inc['state']} to {status}")
        inc["state"] = status
        self.log(db, run, inc["id"], status, details)

    @staticmethod
    def save(db, run, inc):
        db.execute(
            """INSERT INTO incidents VALUES(?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET status=excluded.status,body=excluded.body""",
            (inc["id"], run["id"], inc["device"], inc["kind"], inc["state"], pack(inc)),
        )

    def read_incident(self, body):
        incident = json.loads(body)
        if self.analyst:
            case_state(incident)
        return incident

    def get(self, db, run, id):
        row = db.execute(
            "SELECT body FROM incidents WHERE run=? AND id=?", (run["id"], id)
        ).fetchone()
        if not row:
            raise KeyError("Incident not found in the current run")
        return self.read_incident(row[0])

    def verify(self, db, run, inc, row):
        run_id = run["id"]
        baseline = probe(
            inc["device"],
            row,
            self.leases(db, run_id, (inc["id"],)),
            json.loads(run["conditions"]),
        )
        result = probe(
            inc["device"],
            row,
            self.leases(db, run_id),
            json.loads(run["conditions"]),
        )
        safety = service_safety_delta(
            baseline["service_health"],
            result["service_health"],
            downstream(inc["device"]),
        )
        probe_safe = bool(result.get("safe", False))
        baseline_probe_safe = bool(baseline.get("safe", False))
        result["absolute_safe"] = safety["absolute_safe"]
        # A pre-existing absolute floor failure may remain unchanged, but a
        # failed candidate readback while the baseline was healthy must remain
        # a hard verification failure.
        result["safe"] = bool(
            safety["relative_safe"]
            and (probe_safe or not baseline_probe_safe)
        )
        result["review_required"] = safety["requires_human_review"]
        result["safety"] = safety
        return result

    def release(self, db, run, inc):
        db.execute("DELETE FROM leases WHERE owner=? AND run=?", (inc["id"], run["id"]))
        inc["policy"] = "monitor"
        inc["lease_active"] = False
        self.log(db, run, inc["id"], "lease_released", {"owner": inc["id"]})

    def validate_containment(self, db, run, inc, row):
        result = self.verify(db, run, inc, row)
        inc["verification"] = result
        self.log(db, run, inc["id"], "probe_readback", result)
        if result["safe"] and result["contained"]:
            if inc["state"] == "verifying":
                self.transition(db, run, inc, "contained")
            if result.get("review_required") and inc["state"] == "contained":
                self.transition(
                    db,
                    run,
                    inc,
                    "human_review",
                    reason="An affected ambient service floor remains below its absolute guarantee",
                    safety=result.get("safety"),
                )
        else:
            self.transition(db, run, inc, "verification_failed")
            self.release(db, run, inc)
            self.transition(
                db, run, inc, "rolled_back", readback=self.verify(db, run, inc, row)
            )
            self.transition(
                db,
                run,
                inc,
                "human_review",
                reason="Service or containment probe failed",
            )

    def ingest(self, db, run, key, scenario, source=None, replayed_from=None):
        run["tick"] += 1
        db.execute("UPDATE runs SET tick=? WHERE id=?", (run["tick"], run["id"]))
        row = (
            observe(key, scenario, run["tick"], run["seed"])
            if source is None
            else source
        )
        detection = detector().inspect(row)
        received_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        sid = db.execute(
            """INSERT INTO samples(run,tick,device,scenario,body,flagged,received_at,replayed_from)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                run["id"],
                run["tick"],
                key,
                scenario,
                pack(row),
                int(detection["flag"]),
                received_at,
                replayed_from,
            ),
        ).lastrowid
        if replayed_from is not None:
            self.log(
                db,
                run,
                None,
                "observation_replayed",
                {"sample": sid, "source_sample": replayed_from, "device": key},
            )
        if not detection["flag"]:
            return {"sample": sid, "incident": None}
        kind = signature(row)
        existing = db.execute(
            """SELECT body FROM incidents WHERE run=? AND device=? AND kind=?
               AND status IN ('contained','human_review')
               AND (NOT ? OR COALESCE(json_extract(body, '$.case.status'), 'new') != 'resolved')
               ORDER BY rowid DESC LIMIT 1""",
            (run["id"], key, kind, self.analyst),
        ).fetchone()
        if existing:
            inc = self.read_incident(existing[0])
            inc["count"] += 1
            inc.update(
                last_sample=sid,
                latest=row,
                detection=detection,
                priority=priority(key, row, detection, inc["count"]),
            )
            self.log(db, run, inc["id"], "related_observation", {"sample": sid})
            if inc.get("lease_active", inc["state"] == "contained"):
                self.validate_containment(db, run, inc, row)
        else:
            inc = dict(
                id="O3-" + uuid4().hex[:12],
                device=key,
                kind=kind,
                state="new",
                sample=sid,
                last_sample=sid,
                latest=row,
                telemetry=row,
                count=1,
                scenario=scenario,
                policy="monitor",
                detection=detection,
                priority=priority(key, row, detection, 1),
                playbook=playbook(key, kind),
            )
            self.transition(db, run, inc, "detected", sample=sid)
            self.transition(db, run, inc, "triaged", priority=inc["priority"])
            best, inc["candidates"] = compare(
                key, row, self.leases(db, run["id"]), json.loads(run["conditions"])
            )
            if self.analyst:
                case_state(inc)
                self.transition(
                    db, run, inc, "human_review",
                    reason="Waiting for an analyst decision" if best else "No candidate meets all hard constraints",
                )
            elif best is None:
                self.transition(
                    db,
                    run,
                    inc,
                    "human_review",
                    reason="No candidate meets all hard constraints",
                )
            else:
                inc["selected"] = best["action"]
                self.transition(
                    db, run, inc, "response_selected", action=best["action"]
                )
                self.transition(db, run, inc, "executing", playbook=inc["playbook"])
                db.execute(
                    "INSERT INTO leases VALUES(?,?,?,?)",
                    (inc["id"], run["id"], key, best["action"]),
                )
                inc["policy"] = best["action"]
                inc["lease_active"] = True
                self.transition(db, run, inc, "verifying")
                self.validate_containment(db, run, inc, row)
        if self.analyst:
            inc["received_at"] = received_at
        self.save(db, run, inc)
        if existing and inc["state"] == "human_review" and not inc.get("lease_active"):
            self.recheck(db, run)
        db.execute(
            """INSERT INTO alerts(id,run,sample_id,incident_id,device,category,severity,
                                  reason,detection,event_time,received_at,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(sample_id) DO NOTHING""",
            (
                "ALT-" + uuid4().hex, run["id"], sid, inc["id"], key, kind,
                priority(key, row, detection, 1)["level"],
                "The hybrid detector flagged this synthetic observation at its configured threshold.",
                pack(detection), row["time"], received_at, received_at, received_at,
            ),
        )
        return {"sample": sid, "incident": inc}

    def recheck(self, db, run):
        # Releasing a failed policy can expose an earlier incident on the same device.
        # Each additional pass requires a lease removal, bounding the iteration count.
        changed = True
        while changed:
            changed = False
            active = db.execute(
                """SELECT i.body FROM incidents i JOIN leases l ON l.owner=i.id
                                  WHERE i.run=? ORDER BY i.rowid""",
                (run["id"],),
            ).fetchall()
            for stored in active:
                inc = json.loads(stored[0])
                self.validate_containment(db, run, inc, inc["latest"])
                self.save(db, run, inc)
                changed = changed or not inc.get("lease_active", True)

    def recovery_blocker(self, db, run, inc):
        remediation = inc.get("remediation")
        if not remediation:
            return "Record explicit simulated remediation before recovery"
        evidence = db.execute(
            """SELECT id,tick,body,flagged,received_at,replayed_from
               FROM samples WHERE run=? AND device=?
               ORDER BY id DESC LIMIT ?""",
            (run["id"], inc["device"], RECOVERY_CLEAN_WINDOWS),
        ).fetchall()
        if len(evidence) < RECOVERY_CLEAN_WINDOWS:
            return (
                f"Recovery needs {RECOVERY_CLEAN_WINDOWS} consecutive clean observations"
            )
        ordered = list(reversed(evidence))
        remediation_time = datetime.fromisoformat(remediation["observed_at"])
        remediation_tick = int(remediation["event_tick"])
        parsed: list[tuple[int, datetime, datetime]] = []
        previous_received = None
        previous_event = None
        for sample in ordered:
            body = json.loads(sample["body"])
            if (
                sample["id"] <= inc["last_sample"]
                or int(sample["tick"]) <= remediation_tick
                or sample["flagged"]
                or sample["replayed_from"] is not None
                or not sample["received_at"]
            ):
                return (
                    "Recovery needs consecutive non-replayed clean observations "
                    "newer than remediation"
                )
            try:
                observed_at = datetime.fromisoformat(sample["received_at"])
                event_at = datetime.fromisoformat(body["time"])
            except (KeyError, TypeError, ValueError):
                return "Recovery evidence is missing a valid event or receipt timestamp"
            if observed_at <= remediation_time or event_at <= datetime.fromisoformat(
                remediation["simulated_at"]
            ):
                return "Recovery evidence predates simulated remediation"
            if (
                previous_received is not None
                and observed_at <= previous_received
            ) or (previous_event is not None and event_at <= previous_event):
                return "Recovery evidence timestamps are not strictly increasing"
            previous_received, previous_event = observed_at, event_at
            parsed.append((int(sample["tick"]), observed_at, event_at))
        dwell = (parsed[-1][2] - parsed[0][2]).total_seconds()
        if dwell < RECOVERY_CLEAN_DWELL_SECONDS:
            return (
                f"Recovery needs a {RECOVERY_CLEAN_DWELL_SECONDS}-second clean "
                "simulated dwell period"
            )
        latest = evidence[0]
        remaining = [
            tuple(r)
            for r in db.execute(
                "SELECT device,action FROM leases WHERE run=? AND owner!=?",
                (run["id"], inc["id"]),
            )
        ]
        conditions = json.loads(run["conditions"])
        row = json.loads(latest["body"])
        current_leases = self.leases(db, run["id"])
        before = probe(inc["device"], row, current_leases, conditions)
        projected = probe(inc["device"], row, remaining, conditions)
        safety = service_safety_delta(
            before["service_health"], projected["service_health"], downstream(inc["device"])
        )
        if not projected["contained"]:
            return "Releasing the policy would exceed the residual threat budget"
        if not safety["relative_safe"]:
            return "Releasing the policy would introduce or worsen a service-floor violation"
        if safety["requires_human_review"]:
            return "Releasing the policy would violate containment or a service floor"

        # Check other leases whose downstream service paths overlap the policy
        # being released, not only incidents on the same physical device.
        sharing = db.execute(
            """SELECT i.body FROM incidents i JOIN leases l ON l.owner=i.id
               WHERE l.run=? AND l.owner!=?""",
            (run["id"], inc["id"]),
        ).fetchall()
        for record in sharing:
            other = json.loads(record["body"])
            overlap = set(downstream(inc["device"])) & set(downstream(other["device"]))
            if not overlap and other["device"] != inc["device"]:
                continue
            other_before = probe(
                other["device"], other["latest"], current_leases, conditions
            )
            other_after = probe(
                other["device"], other["latest"], remaining, conditions
            )
            other_safety = service_safety_delta(
                other_before["service_health"],
                other_after["service_health"],
                overlap or downstream(other["device"]),
            )
            if not other_after["contained"] or not other_safety["relative_safe"]:
                return "Releasing the policy would expose incident " + other["id"]
        return None

    def record_remediation(self, db, run, id, evidence_type):
        if evidence_type not in REMEDIATION_TYPES:
            raise ValueError("Unknown simulated remediation evidence")
        inc = self.get(db, run, id)
        if inc["state"] not in ("contained", "human_review") or not inc.get(
            "lease_active"
        ):
            raise ValueError("Remediation evidence requires an active containment lease")
        observed_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        simulated_at = (
            EPOCH + timedelta(seconds=int(run["tick"]) * WINDOW)
        ).isoformat()
        remediation = {
            "type": evidence_type,
            "event_tick": int(run["tick"]),
            "simulated_at": simulated_at,
            "observed_at": observed_at,
            "source": "operator_attested_synthetic_action",
        }
        inc["remediation"] = remediation
        self.log(db, run, id, "simulated_remediation_recorded", remediation)
        self.save(db, run, inc)
        return inc

    def _joint_plan(
        self, db, run, incident_ids, simulation_replicates=5, context=None, planning_tick=None
    ):
        from foresight import evaluate_joint

        ids = tuple(dict.fromkeys(str(value) for value in incident_ids))
        if len(ids) != len(incident_ids):
            raise ValueError("Each incident can appear only once in a joint plan")
        if not 1 <= len(ids) <= 3:
            raise ValueError("Joint response planning supports one to three incidents")
        incidents = [self.get(db, run, identifier) for identifier in ids]
        if len({inc["device"] for inc in incidents}) != len(incidents):
            raise ValueError("Joint planning requires distinct incident devices")
        active_states = ("contained", "human_review", "rolled_back") if self.analyst else ("contained", "human_review")
        for inc in incidents:
            if inc["state"] not in active_states:
                raise ValueError("Joint planning requires an active incident")
            if self.analyst and case_state(inc)["status"] == "resolved":
                raise ValueError("A resolved case cannot be planned")
            if not self.analyst and not inc.get("lease_active"):
                raise ValueError("Every planned incident needs an active response lease")
            if inc.get("lease_active") and not db.execute(
                "SELECT 1 FROM leases WHERE owner=? AND run=?",
                (inc["id"], run["id"]),
            ).fetchone():
                raise ValueError("An incident response lease is missing")

        all_leases = self.leases(db, run["id"])
        remaining = self.leases(db, run["id"], ids)
        current_actions = []
        for inc in incidents:
            row = db.execute(
                "SELECT action FROM leases WHERE owner=? AND run=?",
                (inc["id"], run["id"]),
            ).fetchone()
            current_actions.append(row["action"] if row else "monitor")
        conditions = json.loads(run["conditions"])
        current = probe(
            incidents[0]["device"],
            incidents[0].get("latest") or incidents[0]["telemetry"],
            all_leases,
            conditions,
        )
        history_rows = db.execute(
            """SELECT details FROM audit WHERE run=? AND event='probe_readback'
               ORDER BY seq DESC LIMIT 3""",
            (run["id"],),
        ).fetchall()
        history = tuple(
            json.loads(row["details"]).get("service_health", {})
            for row in reversed(history_rows)
            if json.loads(row["details"]).get("service_health")
        )
        return evaluate_joint(
            incidents,
            run_seed=int(run["seed"]),
            run_id=int(run["id"]),
            tick=int(run["tick"]) if planning_tick is None else planning_tick,
            capacities=conditions,
            active_leases=remaining,
            observed_services=current["service_health"],
            history=history,
            current_actions=tuple(current_actions),
            simulation_replicates=simulation_replicates,
            context=context,
        )

    @staticmethod
    def _joint_plan_response(plan, limit=12):
        return {
            **plan,
            "candidates": plan["candidates"][:limit],
            "omitted_candidate_count": max(0, len(plan["candidates"]) - limit),
        }

    def _plan_revision(self, db, run, ids):
        incidents = [self.get(db, run, identifier) for identifier in ids]
        history = db.execute(
            "SELECT seq FROM audit WHERE run=? AND event='probe_readback' ORDER BY seq DESC LIMIT 3",
            (run["id"],),
        )
        context = [
            run["id"], run["seed"], run["conditions"], self.leases(db, run["id"]),
            [row["seq"] for row in history],
            [(inc["id"], inc["last_sample"], inc["state"], case_state(inc)["version"]) for inc in incidents],
        ]
        return sha256(pack(context).encode()).hexdigest()

    def _reviewed_plan(self, db, run, incident_ids, actor, plan_id, approve, *, check_revision=True):
        if actor is None:
            raise PermissionError("Sign in as an analyst or lead")
        incidents = [self.get(db, run, identifier) for identifier in incident_ids]
        for inc in incidents:
            case = require_owner(inc, actor)
            if approve and case["classification"] != "threat":
                raise ValueError("Confirm every case as a threat before approving containment")
        entry = db.execute(
            "SELECT body FROM case_plans WHERE id=? AND run=? AND actor=? AND incident_ids=?",
            (plan_id, run["id"], actor.username, pack(list(incident_ids))),
        ).fetchone()
        if entry is None:
            if not check_revision:
                return incidents, None
            raise ValueError("Calculate a fresh response plan before recording a decision")
        preview = json.loads(entry["body"])
        if check_revision and preview["revision"] != self._plan_revision(db, run, incident_ids):
            raise ValueError("The case or its response context changed. Calculate a fresh plan")
        if check_revision and approve and preview["actions"] is None:
            raise ValueError("There is no safe response to approve")
        if check_revision and approve and "plan" not in preview:
            raise ValueError("Calculate a fresh response plan to record the exact approval evidence")
        return incidents, preview

    def _record_response_decision(self, db, run, incidents, actor, plan_id, note, approve, *, group_id=None):
        details = actor_details(actor) | {"note": decision_note(note), "plan_id": plan_id}
        if group_id is not None:
            details["group_id"] = group_id
        occurred_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        event = "response_approved" if approve else "response_rejected"
        for inc in incidents:
            case_state(inc)["version"] += 1
            self.log(db, run, inc["id"], event, details, occurred_at=occurred_at)
            self.save(db, run, inc)
        db.execute("DELETE FROM case_plans WHERE id=?", (plan_id,))
        return details | {"approved_at": occurred_at}

    def foresight_plan(self, incident_ids, actor=None, *, review_only=False):
        from foresight import engine

        if self.analyst and actor is None and not review_only:
            raise PermissionError("Sign in as an analyst or lead")
        engine()
        record_preview = self.analyst and not review_only
        with self.transaction(record_preview) as db:
            run = self.current(db)
            plan = self._joint_plan(db, run, incident_ids)
            if record_preview:
                plan_id = uuid4().hex
                plan["plan_id"] = plan_id
                incidents = [self.get(db, run, identifier) for identifier in incident_ids]
                preview = {
                    "revision": self._plan_revision(db, run, incident_ids),
                    "tick": run["tick"],
                    "actions": plan["selected"]["actions"] if plan["selected"] else None,
                    "cases": [
                        {"id": inc["id"], "device": inc["device"], "sample_id": inc["last_sample"],
                         "case_version": case_state(inc)["version"]}
                        for inc in incidents
                    ],
                    "plan": plan,
                    "observations": self._interlock_observations(db, run, incidents),
                }
                db.execute(
                    """INSERT INTO case_plans VALUES(?,?,?,?,?)
                       ON CONFLICT(run,actor,incident_ids) DO UPDATE SET id=excluded.id,body=excluded.body""",
                    (plan_id, run["id"], actor.username, pack(list(incident_ids)), pack(preview)),
                )
            return plan

    @staticmethod
    def _lease_rows(db, run_id):
        return [dict(row) for row in db.execute(
            "SELECT owner,run,device,action FROM leases WHERE run=? ORDER BY owner", (run_id,),
        )]

    @staticmethod
    def _interlock_observations(db, run, incidents):
        _, support = dependencies(incidents)
        observations = {}
        for device in support:
            row = db.execute(
                """SELECT id AS sample_id,tick,flagged FROM samples WHERE run=? AND device=?
                   AND replayed_from IS NULL ORDER BY id DESC LIMIT 1""",
                (run["id"], device),
            ).fetchone()
            if row is not None:
                observations[device] = dict(row)
        return observations

    @staticmethod
    def _active_group_overlap(db, run, ids):
        return [dict(row) for row in db.execute(
            """SELECT g.id AS group_id,m.owner AS incident_id,l.device,l.action FROM response_groups g
               JOIN response_group_members m ON m.group_id=g.id
               JOIN leases l ON l.owner=m.owner AND l.run=g.run AND l.action=m.action
               WHERE g.run=? AND g.state IN ('active','active_review','partially_recovered')
               AND m.owner IN (""" + ",".join("?" for _ in ids) + ") ORDER BY g.id,m.owner",
            (run["id"], *ids),
        )]

    def _interlock_preflight(self, db, run, ids, incidents, preview, overlap):
        stale = "The case or its response context changed. Calculate and approve a fresh plan"
        if preview is None:
            return "approval_revision", "Calculate a fresh response plan before recording a decision", {}
        if "plan" not in preview:
            return "approval_revision", "Calculate a fresh response plan to record the exact approval evidence", {}
        if preview["actions"] is None:
            return "approval_revision", "There is no safe response to approve. Review the evidence and calculate a fresh plan", {
                "horizon_rejections": preview["plan"]["rejection_reasons"],
            }
        observations = self._interlock_observations(db, run, incidents)
        active_incidents = [self.read_incident(row["body"]) for row in db.execute(
            "SELECT i.id,i.body FROM incidents i JOIN leases l ON l.owner=i.id AND l.run=i.run WHERE i.run=? ORDER BY l.owner",
            (run["id"],),
        ) if row["id"] not in ids]
        actual_revision = self._plan_revision(db, run, ids)
        evidence = current_effects(
            incidents, preview["actions"], self._lease_rows(db, run["id"]), active_incidents,
            json.loads(run["conditions"]), preview, observations,
        ) | {
            "active_response_groups": overlap,
            "approved_actions": preview["actions"],
            "observations": observations,
            "approved_revision": preview["revision"], "current_revision": actual_revision,
            "approved_cases": preview["cases"],
            "current_cases": [
                {"id": inc["id"], "device": inc["device"], "sample_id": inc["last_sample"],
                 "case_version": case_state(inc)["version"]}
                for inc in incidents
            ],
        }
        safety = evidence["service_safety"]
        if overlap:
            return "overlapping_actions", "Roll back the active joint response group before applying an overlapping plan", evidence
        if evidence["device_changes"] or evidence["new_flags"]:
            return "device_state", stale + " because a target or supporting device changed", evidence
        if not safety["relative_safe"]:
            return "combined_service_limits", stale + " because the combined controls breach a service limit", evidence
        if safety["requires_human_review"]:
            return "combined_service_limits", "An affected service is already below its floor. Review and approve a fresh plan", evidence
        overlapping_ids = {item["incident_id"] for item in evidence["overlapping_actions"]}
        if any(risk > evidence["risk_limit"] for id, risk in evidence["combined_residual_risk"].items() if id in overlapping_ids):
            return "combined_risk_limit", "An overlapping incident exceeds the combined residual risk limit. Review and approve a fresh plan", evidence
        if preview["revision"] != actual_revision:
            old_leases = sorted(tuple(row) for row in preview["plan"]["scenario_snapshot"]["active_leases"])
            remaining = sorted(self.leases(db, run["id"], ids))
            if old_leases != remaining and evidence["overlapping_actions"]:
                return "overlapping_actions", stale + " because actions sharing a service changed", evidence
            return "approval_revision", stale, evidence
        return None, None, evidence

    def _record_interlock(self, db, run, incidents, actor, plan_id, stage, outcome, check, reason, evidence, group_id=None):
        decision = actor_details(actor) | {
            "plan_id": plan_id, "incident_ids": [inc["id"] for inc in incidents],
            "stage": stage, "outcome": outcome, "check": check, "reason": reason, "evidence": evidence,
        }
        if group_id is not None:
            decision["group_id"] = group_id
        for inc in incidents:
            self.log(db, run, inc["id"], "interlock_decision", decision)
            if outcome == "blocked" and "human_review" in TRANSITIONS.get(inc["state"], ()):
                self.transition(db, run, inc, "human_review", reason=reason, plan_id=plan_id)
                self.save(db, run, inc)
        if outcome == "blocked":
            db.execute(
                "DELETE FROM case_plans WHERE id=? AND run=? AND actor=? AND incident_ids=?",
                (plan_id, run["id"], actor.username, pack(decision["incident_ids"])),
            )
        return decision

    def apply_joint(self, incident_ids, request_id=None, context=None, *, actor=None, plan_id=None, note=None):
        result = self._apply_joint(incident_ids, request_id, context, actor=actor, plan_id=plan_id, note=note)
        decision = result.get("interlock")
        if decision and decision["outcome"] == "blocked":
            # A refusal is a durable outcome. Raise only after the transaction commits it.
            raise InterlockRefusal(decision)
        return result

    def _apply_joint(self, incident_ids, request_id=None, context=None, *, actor=None, plan_id=None, note=None):
        from foresight import engine, verify_joint

        if self.analyst and (actor is None or not plan_id):
            raise PermissionError("Approve a reviewed response plan before applying controls")
        engine()  # Complete training before holding SQLite's write lock.
        with self.transaction() as db:
            body = {"incident_ids": list(incident_ids)}
            if context:
                body["context"] = context
            if self.analyst:
                body.update(plan_id=plan_id, note=note, **actor_details(actor))
            payload = pack(["joint_apply", dict(sorted(body.items()))])
            if request_id:
                prior = db.execute(
                    "SELECT payload,result FROM requests WHERE key=?", (request_id,)
                ).fetchone()
                if prior:
                    if prior["payload"] != payload:
                        raise ValueError(
                            "Request key already used for a different command"
                        )
                    return json.loads(prior["result"])

            def cache(result):
                if request_id:
                    db.execute(
                        "INSERT INTO requests VALUES(?,?,?)",
                        (request_id, payload, pack(result)),
                    )
                return result

            run = self.current(db)
            requested_ids = tuple(incident_ids)
            if self.analyst:
                approved_cases, preview = self._reviewed_plan(
                    db, run, requested_ids, actor, plan_id, approve=True, check_revision=False,
                )
                decision_note(note)
                overlap = self._active_group_overlap(db, run, requested_ids)
                check, reason, evidence = self._interlock_preflight(
                    db, run, requested_ids, approved_cases, preview, overlap,
                )

                def refuse(check, reason):
                    decision = self._record_interlock(
                        db, run, approved_cases, actor, plan_id, "preflight", "blocked", check, reason, evidence,
                    )
                    return cache({"state": "human_review", "interlock": decision})

                if check:
                    return refuse(check, reason)
            else:
                preview = None
                if requested_ids and self._active_group_overlap(db, run, requested_ids):
                    raise ValueError("Roll back the active joint response group before applying an overlapping plan")
            try:
                plan = self._joint_plan(
                    db, run, incident_ids, context=context,
                    planning_tick=preview["tick"] if preview else None,
                )
            except ValueError as exc:
                if preview is None:
                    raise
                return refuse("device_state", str(exc) + ". Review and approve a fresh plan")
            ids = tuple(plan["scenario_snapshot"]["incident_ids"])
            incidents = [self.get(db, run, identifier) for identifier in ids]
            if preview:
                model = {key: plan[key] for key in ("model_version", "forecast_method")}
                reviewed_model = {key: preview["plan"].get(key) for key in model}
                if model != reviewed_model:
                    evidence["model_change"] = {"before": reviewed_model, "after": model}
                    return refuse("approval_revision", "The Horizon model or forecast method changed. Calculate and approve a fresh plan")
                reviewed_context = preview["plan"]["scenario_snapshot"]["context"]
                current_context = plan["scenario_snapshot"]["context"]
                if pack(reviewed_context) != pack(current_context):
                    evidence["simulation_context_change"] = {"before": reviewed_context, "after": current_context}
                    return refuse("approval_revision", "The reviewed simulation context changed. Calculate and approve a fresh plan")
                candidate = next((row for row in plan["candidates"] if row["actions"] == preview["actions"]), None)
                if candidate is not None:
                    evidence["horizon"] = {
                        "risk_budget_ok": candidate["risk_budget_ok"],
                        "relative_service_safe": candidate["relative_service_safe"],
                        "requires_human_review": candidate["requires_human_review"],
                        "counterfactual": candidate["simulated_counterfactual"], "model_version": plan["model_version"],
                    }
                    if not candidate["relative_service_safe"] or candidate["requires_human_review"]:
                        return refuse("combined_service_limits", "The approved actions breach a Horizon service limit. Calculate and approve a fresh plan")
                    if not candidate["risk_budget_ok"]:
                        return refuse("combined_risk_limit", "The approved actions breach the Horizon residual risk limit. Calculate and approve a fresh plan")
                if plan["selected"] is None or plan["selected"]["actions"] != preview["actions"]:
                    return refuse("approval_revision", "The proposed action changed. Calculate and approve a fresh plan")
            if plan["selected"] is None:
                for inc in incidents:
                    reason = "; ".join(plan["rejection_reasons"]) or (
                        "No joint response satisfies the safety constraints"
                    )
                    if inc["state"] == "contained":
                        self.transition(db, run, inc, "human_review", reason=reason)
                    else:
                        self.log(
                            db,
                            run,
                            inc["id"],
                            "joint_plan_rejected",
                            {"reason": reason, "plan": self._joint_plan_response(plan, 0)},
                        )
                    inc["foresight_plan"] = self._joint_plan_response(plan, 0)
                    self.save(db, run, inc)
                return cache(
                    {
                        "state": "human_review",
                        "plan": self._joint_plan_response(plan),
                    }
                )

            selected = plan["selected"]
            actions = dict(selected["actions"])
            before_leases = self._lease_rows(db, run["id"])
            previous = [lease for lease in before_leases if lease["owner"] in ids]
            if not self.analyst and len(previous) != len(ids):
                raise ValueError("Every joint incident must own a response lease")
            base_leases = self.leases(db, run["id"], ids)
            previous_by_owner = {row["owner"]: row for row in previous}
            current_actions = tuple(previous_by_owner.get(owner, {}).get("action", "monitor") for owner in ids)

            group_id = "O3G-" + uuid4().hex[:16]
            selected_candidate = dict(selected)
            approval = None
            interlock = []
            if preview:
                decision = self._record_response_decision(
                    db, run, incidents, actor, plan_id, note, approve=True, group_id=group_id,
                )
                approval = decision | {
                    "revision": preview["revision"],
                    "reviewed_tick": preview["tick"],
                    "cases": preview["cases"],
                    "plan": preview["plan"],
                }
                interlock.append(self._record_interlock(
                    db, run, incidents, actor, plan_id, "preflight", "allowed", "preflight_passed",
                    "The exact approved actions passed the current device, overlap, risk and service checks",
                    evidence, group_id,
                ))
            db.execute(
                "DELETE FROM leases WHERE run=? AND owner IN ("
                + ",".join("?" for _ in ids)
                + ")",
                (run["id"], *ids),
            )
            db.execute(
                """INSERT INTO response_groups(id,run,state,body,created_tick)
                   VALUES(?,?,?,?,?)""",
                (
                    group_id,
                    run["id"],
                    "applying",
                    pack(
                        {
                            "group_id": group_id,
                            "incident_ids": list(ids),
                            "actions": actions,
                            "previous_leases": previous,
                            "approval": approval,
                            "plan": {
                                "model_version": plan["model_version"],
                                "forecast_method": plan["forecast_method"],
                                "run_seed": plan["run_seed"],
                                "run_id": plan["run_id"],
                                "tick": plan["tick"],
                                "baseline": plan["baseline"],
                                "selected": selected_candidate,
                            },
                        }
                    ),
                    run["tick"],
                ),
            )
            for inc in incidents:
                action = actions[inc["id"]]
                if self.analyst and inc["state"] == "rolled_back":
                    self.transition(db, run, inc, "human_review", reason="A new response was approved")
                db.execute(
                    "INSERT INTO leases VALUES(?,?,?,?)",
                    (inc["id"], run["id"], inc["device"], action),
                )
                db.execute(
                    "INSERT INTO response_group_members VALUES(?,?,?)",
                    (group_id, inc["id"], action),
                )
                inc.update(
                    selected=action,
                    policy=action,
                    lease_active=True,
                    joint_group=group_id,
                    foresight_plan={
                        "model_version": plan["model_version"],
                        "forecast_method": plan["forecast_method"],
                        "selected_action": action,
                        "predicted": selected_candidate["predicted"],
                        "simulated_counterfactual": selected_candidate[
                            "simulated_counterfactual"
                        ],
                        "safety": selected_candidate["safety"],
                    },
                )
                self.log(
                    db,
                    run,
                    inc["id"],
                    "joint_response_selected",
                    {
                        "group_id": group_id,
                        "action": action,
                        "incident_ids": list(ids),
                        "evaluated_combinations": plan["evaluated_combinations"],
                        "selection_latency_ms": plan["selection_latency_ms"],
                    },
                )
                self.save(db, run, inc)

            prediction = selected_candidate["predicted"]["60"]
            verification = verify_joint(
                incidents,
                selected_actions=actions,
                predicted_services={
                    service: values["predicted"]
                    for service, values in prediction["services"].items()
                },
                predicted_residual=prediction["residual_risk"]["predicted"],
                current_actions=current_actions,
                run_seed=int(run["seed"]),
                run_id=int(run["id"]),
                tick=int(run["tick"]),
                capacities=json.loads(run["conditions"]),
                active_leases=base_leases,
                observed_services=plan["scenario_snapshot"]["observed_services"],
                history=tuple(plan["scenario_snapshot"]["service_history"]),
                verification_seeds=(300_007, 300_180, 300_353),
                context=plan["scenario_snapshot"]["context"],
            )
            verified_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            group_state = (
                "verification_failed_restored"
                if not verification["verified"]
                else "active_review"
                if verification["prediction_disagreement"]
                else "active"
            )
            automatic_rollback = None
            if not verification["verified"]:
                db.execute(
                    "DELETE FROM leases WHERE run=? AND owner IN ("
                    + ",".join("?" for _ in ids)
                    + ")",
                    (run["id"], *ids),
                )
                for lease in previous:
                    db.execute(
                        "INSERT INTO leases VALUES(?,?,?,?)",
                        (
                            lease["owner"],
                            lease["run"],
                            lease["device"],
                            lease["action"],
                        ),
                    )
                restored = self._lease_rows(db, run["id"])
                if restored != before_leases:
                    raise RuntimeError("Atomic joint rollback could not restore prior leases")
                automatic_rollback = {
                    "reason": "Independent temporal verification failed",
                    "recorded_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                    "lease_set_restored": True,
                    "verified": True,
                    "previous_leases": previous,
                    "restored_leases": restored,
                    "source": "atomic SQLite joint lease rollback",
                }
                for inc in incidents:
                    old = previous_by_owner.get(inc["id"])
                    if inc["state"] in ("contained", "human_review"):
                        self.transition(
                            db,
                            run,
                            inc,
                            "verification_failed",
                            reason="Independent temporal verification failed",
                            temporal_verification=verification,
                            group_id=group_id,
                        )
                        self.transition(
                            db,
                            run,
                            inc,
                            "rolled_back",
                            restored_previous_lease=old is not None,
                            group_id=group_id,
                        )
                        self.transition(
                            db,
                            run,
                            inc,
                            "human_review",
                            reason="Verification failed and the previous control state was restored",
                        )
                    inc.update(
                        policy=old["action"] if old else "monitor",
                        lease_active=old is not None,
                        temporal_verification=verification,
                    )
                    if old:
                        inc["selected"] = old["action"]
                    else:
                        inc.pop("selected", None)
                    inc.pop("joint_group", None)
                    self.save(db, run, inc)
            else:
                for inc in incidents:
                    inc["temporal_verification"] = verification
                    if verification["prediction_disagreement"]:
                        if inc["state"] == "contained":
                            self.transition(
                                db,
                                run,
                                inc,
                                "human_review",
                                reason="Temporal prediction disagreed with independent simulated verification",
                                prediction_observation_error=verification[
                                    "prediction_observation_service_error_max"
                                ],
                            )
                        else:
                            self.log(
                                db,
                                run,
                                inc["id"],
                                "prediction_observation_disagreement",
                                verification,
                            )
                    else:
                        if inc["state"] == "human_review":
                            self.transition(db, run, inc, "contained", group_id=group_id)
                        self.log(
                            db,
                            run,
                            inc["id"],
                            "temporal_verification_passed",
                            verification,
                        )
                    self.save(db, run, inc)
            body = json.loads(
                db.execute(
                    "SELECT body FROM response_groups WHERE id=?", (group_id,)
                ).fetchone()["body"]
            )
            body["verification"] = verification
            body["verified_at"] = verified_at
            if automatic_rollback:
                body["rollback"] = automatic_rollback
            if preview:
                if automatic_rollback:
                    outcome = "rolled_back"
                    failure = (
                        "Independent verification exceeded the residual risk limit"
                        if verification.get("risk_budget_safe") is False
                        else "Independent verification failed a service floor"
                        if verification.get("relative_service_safe") is False or verification.get("requires_human_review")
                        else "Independent verification failed"
                    )
                    reason = failure + ". The prior control state was restored"
                elif verification["prediction_disagreement"]:
                    outcome = "review"
                    reason = "Independent verification passed safety checks but disagreed with the predicted service outcome"
                else:
                    outcome = "verified"
                    reason = "Independent verification passed the risk and service safety checks"
                observed = {key: verification[key] for key in (
                    "verified", "risk_budget_safe", "relative_service_safe", "requires_human_review",
                    "residual_budget", "observed_mean_residual_60s", "observed_mean_services_60s",
                    "observed_floor_breaches", "prediction_disagreement", "seeds",
                ) if key in verification}
                if automatic_rollback:
                    observed["lease_set_restored"] = automatic_rollback["lease_set_restored"]
                interlock.append(self._record_interlock(
                    db, run, incidents, actor, plan_id, "verification", outcome, "independent_verification",
                    reason, observed, group_id,
                ))
                body["interlock"] = interlock
            db.execute(
                "UPDATE response_groups SET state=?,body=? WHERE id=?",
                (group_state, pack(body), group_id),
            )
            self.log(
                db,
                run,
                None,
                "joint_response_" + group_state,
                {
                    "group_id": group_id,
                    "incident_ids": list(ids),
                    "actions": actions,
                    "verification": verification,
                },
            )
            return cache(
                {
                    "state": (
                        "human_review"
                        if group_state != "active"
                        else "contained"
                    ),
                    "group_id": group_id,
                    "actions": actions,
                    "verification": verification,
                    "plan": self._joint_plan_response(plan),
                    "interlock_decisions": interlock,
                    "incidents": [
                        self.get(db, run, identifier) for identifier in ids
                    ],
                }
            )

    def rollback_joint(self, db, run, group_id, actor=None):
        row = db.execute(
            "SELECT * FROM response_groups WHERE id=? AND run=?",
            (group_id, run["id"]),
        ).fetchone()
        if not row:
            raise KeyError("Joint response group not found in the current run")
        if row["state"] == "rolled_back":
            return json.loads(row["body"]) | {"state": "rolled_back"}
        if row["state"] not in ("active", "active_review", "partially_recovered"):
            raise ValueError("This joint response group cannot be rolled back")
        body = json.loads(row["body"])
        owners = tuple(
            item["owner"]
            for item in db.execute(
                """SELECT m.owner FROM response_group_members m
                   JOIN leases l ON l.owner=m.owner AND l.action=m.action
                   WHERE m.group_id=? AND l.run=? ORDER BY m.owner""",
                (group_id, run["id"]),
            )
            if self.get(db, run, item["owner"]).get("joint_group") == group_id
        )
        if not owners:
            raise ValueError("Joint response group no longer owns any active leases")
        if self.analyst:
            if actor is None:
                raise PermissionError("Sign in as an analyst or lead")
            if actor.role != "lead":
                for owner in owners:
                    require_owner(self.get(db, run, owner), actor)
        before_rows = [
            dict(item)
            for item in db.execute(
                "SELECT owner,device,action FROM leases WHERE run=? ORDER BY owner",
                (run["id"],),
            )
        ]
        db.execute(
            "DELETE FROM leases WHERE run=? AND owner IN ("
            + ",".join("?" for _ in owners)
            + ")",
            (run["id"], *owners),
        )
        previous = [lease for lease in body.get("previous_leases", []) if lease["owner"] in owners]
        for lease in previous:
            db.execute(
                "INSERT INTO leases VALUES(?,?,?,?)",
                (lease["owner"], lease["run"], lease["device"], lease["action"]),
            )
        after = self.leases(db, run["id"])
        expected = [
            (item["device"], item["action"])
            for item in before_rows
            if item["owner"] not in owners
        ] + [
            (item["device"], item["action"]) for item in previous
        ]
        readback = {
            "lease_set_restored": sorted(expected) == sorted(after),
            "previous_leases": previous,
            "restored_leases": [
                {"device": device, "action": action} for device, action in after
            ],
            "source": "atomic SQLite joint lease rollback",
        }
        readback["verified"] = bool(readback["lease_set_restored"])
        occurred_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        if actor:
            readback |= actor_details(actor) | {"recorded_at": occurred_at}
        for owner in owners:
            inc = self.get(db, run, owner)
            previous_lease = next(
                (item for item in previous if item["owner"] == owner), None
            )
            if previous_lease:
                inc.update(
                    policy=previous_lease["action"],
                    selected=previous_lease["action"],
                    lease_active=True,
                )
            else:
                inc.update(policy="monitor", lease_active=False)
                inc.pop("selected", None)
                if inc["state"] == "contained" or (self.analyst and inc["state"] == "human_review"):
                    self.transition(db, run, inc, "rolled_back", group_id=group_id)
            inc["rollback_verification"] = self.verify(db, run, inc, inc["latest"]) | readback
            inc.pop("joint_group", None)
            inc.pop("foresight_plan", None)
            inc.pop("temporal_verification", None)
            self.log(
                db,
                run,
                owner,
                "joint_response_rolled_back",
                {"group_id": group_id, **readback},
                occurred_at=occurred_at if self.analyst else None,
            )
            self.save(db, run, inc)
        body["rollback"] = readback
        db.execute(
            "UPDATE response_groups SET state='rolled_back',body=? WHERE id=?",
            (pack(body), group_id),
        )
        self.log(
            db,
            run,
            None,
            "joint_response_rolled_back",
            {"group_id": group_id, **readback},
            occurred_at=occurred_at if self.analyst else None,
        )
        if not readback["verified"]:
            raise RuntimeError("Atomic joint rollback could not restore prior leases")
        return body | {"state": "rolled_back", "rollback": readback}

    def rollback_joint_command(self, group_id, request_id=None, actor=None):
        with self.transaction() as db:
            body = {"group_id": group_id}
            if self.analyst and actor:
                body.update(actor_details(actor))
            payload = pack(["joint_rollback", dict(sorted(body.items()))])
            if request_id:
                prior = db.execute(
                    "SELECT payload,result FROM requests WHERE key=?", (request_id,)
                ).fetchone()
                if prior:
                    if prior["payload"] != payload:
                        raise ValueError(
                            "Request key already used for a different command"
                        )
                    return json.loads(prior["result"])
            run = self.current(db)
            result = self.rollback_joint(db, run, group_id, actor)
            if request_id:
                db.execute(
                    "INSERT INTO requests VALUES(?,?,?)",
                    (request_id, payload, pack(result)),
                )
            return result

    def finish(self, db, run, id, operation, actor=None):
        inc = self.get(db, run, id)
        if (operation, inc["state"]) in (
            ("rollback", "rolled_back"),
            ("recover", "recovered"),
        ):
            return inc
        if operation == "rollback" and inc.get("joint_group"):
            group = db.execute(
                "SELECT state FROM response_groups WHERE id=? AND run=?",
                (inc["joint_group"], run["id"]),
            ).fetchone()
            if group and group["state"] in (
                "active",
                "active_review",
                "partially_recovered",
            ):
                self.rollback_joint(db, run, inc["joint_group"], actor)
                return self.get(db, run, id)
        lease = db.execute(
            "SELECT action FROM leases WHERE owner=? AND run=?", (id, run["id"])
        ).fetchone()
        if not lease:
            raise ValueError("This incident has no active policy lease")
        if operation == "rollback":
            self.release(db, run, inc)
            result = self.verify(db, run, inc, inc["latest"])
            self.transition(db, run, inc, "rolled_back", readback=result)
            inc["rollback_verification"] = result
        else:
            evidence = db.execute(
                "SELECT id,body,flagged FROM samples WHERE run=? AND device=? ORDER BY id DESC LIMIT 1",
                (run["id"], inc["device"]),
            ).fetchone()
            if not evidence:
                raise ValueError("Recovery evidence was not found")
            row = json.loads(evidence["body"])
            reason = self.recovery_blocker(db, run, inc)
            if reason is None:
                self.release(db, run, inc)
                readback = self.verify(db, run, inc, row)
                inc["recovery_verification"] = readback
                if (
                    readback["contained"]
                    and readback["safe"]
                    and not readback.get("review_required")
                ):
                    self.transition(
                        db,
                        run,
                        inc,
                        "recovered",
                        sample=evidence["id"],
                        readback=readback,
                    )
                else:
                    reason = (
                        "Post-release verification failed; containment policy restored"
                    )
                    db.execute(
                        "INSERT INTO leases VALUES(?,?,?,?)",
                        (id, run["id"], inc["device"], lease["action"]),
                    )
                    inc.update(policy=lease["action"], lease_active=True)
                    self.log(
                        db,
                        run,
                        id,
                        "recovery_policy_restored",
                        {"action": lease["action"], "failed_probe": readback},
                    )
            if reason is not None:
                if inc["state"] != "human_review":
                    self.transition(db, run, inc, "human_review", reason=reason)
                else:
                    self.log(db, run, id, "recovery_declined", {"reason": reason})
        self.save(db, run, inc)
        if operation == "recover" and inc["state"] == "recovered" and inc.get(
            "joint_group"
        ):
            group = db.execute(
                "SELECT state,body FROM response_groups WHERE id=? AND run=?",
                (inc["joint_group"], run["id"]),
            ).fetchone()
            if group and group["state"] in (
                "active",
                "active_review",
                "partially_recovered",
            ):
                group_body = json.loads(group["body"])
                group_body["previous_leases"] = [
                    item
                    for item in group_body.get("previous_leases", [])
                    if item["owner"] != id
                ]
                active_members = db.execute(
                    """SELECT COUNT(*) FROM response_group_members m
                       JOIN leases l ON l.owner=m.owner
                       WHERE m.group_id=? AND l.run=?""",
                    (inc["joint_group"], run["id"]),
                ).fetchone()[0]
                state = "partially_recovered" if active_members else "recovered"
                db.execute(
                    "UPDATE response_groups SET state=?,body=? WHERE id=?",
                    (state, pack(group_body), inc["joint_group"]),
                )
                self.log(
                    db,
                    run,
                    id,
                    "joint_group_member_recovered",
                    {"group_id": inc["joint_group"], "remaining_members": active_members},
                )
        if inc["state"] in ("recovered", "rolled_back"):
            self.recheck(db, run)
        return inc

    def command(self, operation, body, request_id=None, *, actor=None, lead_username=None):
        if self.analyst and actor is None:
            raise PermissionError("Sign in as an analyst or lead")
        if self.analyst and operation in ("reset", "condition") and actor.role != "lead":
            raise PermissionError("Only the lead can reset the lab or change device capacity")
        if not self.analyst and operation in ("case", "joint_reject"):
            raise ValueError("Case decisions require analyst workflow mode")
        if operation == "joint_apply":
            return self.apply_joint(
                body["incident_ids"], request_id, context=body.get("context"),
                actor=actor, plan_id=body.get("plan_id"), note=body.get("note"),
            )
        if operation == "joint_rollback":
            return self.rollback_joint_command(body["group_id"], request_id, actor)
        if operation in ("inject", "replay"):
            detector()  # Cold model fitting must happen before acquiring a database write lock.
        with self.transaction() as db:
            changes = dict(sorted(body.items()))
            if self.analyst:
                changes.update(actor_details(actor))
            payload = pack([operation, changes])
            if request_id:
                prior = db.execute(
                    "SELECT payload,result FROM requests WHERE key=?", (request_id,)
                ).fetchone()
                if prior:
                    if prior["payload"] != payload:
                        raise ValueError(
                            "Request key already used for a different command"
                        )
                    return json.loads(prior["result"])
            run = self.current(db)
            if self.analyst and operation in ("remediate", "rollback", "recover", "replay"):
                require_owner(self.get(db, run, body["id"]), actor)
            if operation == "case":
                inc = self.get(db, run, body["id"])
                has_lease = db.execute(
                    "SELECT 1 FROM leases WHERE owner=? AND run=?", (inc["id"], run["id"])
                ).fetchone() is not None
                event, details = update_case(
                    inc, actor, body["action"], body["version"],
                    body.get("classification"), body.get("note"), lead_username, has_lease,
                )
                self.log(db, run, inc["id"], event, details)
                self.save(db, run, inc)
                result = inc
            elif operation == "joint_reject":
                incidents, _ = self._reviewed_plan(
                    db, run, body["incident_ids"], actor, body["plan_id"], approve=False
                )
                self._record_response_decision(
                    db, run, incidents, actor, body["plan_id"], body["note"], approve=False
                )
                result = {"state": "rejected", "incidents": incidents}
            elif operation == "inject":
                result = self.ingest(db, run, body["device"], body["scenario"])
            elif operation == "replay":
                inc = self.get(db, run, body["id"])
                result = self.ingest(
                    db,
                    run,
                    inc["device"],
                    inc["scenario"],
                    inc["telemetry"],
                    replayed_from=inc["sample"],
                )
            elif operation == "remediate":
                result = self.record_remediation(
                    db, run, body["id"], body["evidence"]
                )
            elif operation in ("rollback", "recover"):
                result = self.finish(db, run, body["id"], operation, actor)
            elif operation == "condition":
                conditions = json.loads(run["conditions"])
                conditions[body["device"]] = body["capacity"]
                run["conditions"] = pack(conditions)
                db.execute(
                    "UPDATE runs SET conditions=? WHERE id=?",
                    (run["conditions"], run["id"]),
                )
                self.log(db, run, None, "capacity_changed", body)
                self.recheck(db, run)
                result = conditions
            elif operation == "reset":
                db.execute("UPDATE runs SET running=0 WHERE id=?", (run["id"],))
                db.execute(
                    "INSERT INTO runs(seed) VALUES(?)", (body.get("seed", 2027),)
                )
                result = self.current(db)
                self.log(db, result, None, "run_created", {})
            elif operation in ("start", "pause"):
                db.execute(
                    "UPDATE runs SET running=? WHERE id=?",
                    (int(operation == "start"), run["id"]),
                )
                self.log(db, run, None, operation, {})
                result = self.current(db)
            else:
                raise ValueError("Unknown command")
            if self.analyst and operation not in ("case", "joint_reject"):
                incident_id = body.get("id")
                if operation == "inject" and result["incident"]:
                    incident_id = result["incident"]["id"]
                self.log(
                    db, result if operation == "reset" else run, incident_id,
                    "operator_" + operation, actor_details(actor) | body,
                )
            if request_id:
                db.execute(
                    "INSERT INTO requests VALUES(?,?,?)",
                    (request_id, payload, pack(result)),
                )
            return result

    def advance(self):
        with self.transaction(False) as db:
            if not self.current(db)["running"]:
                return
        detector()
        with self.transaction() as db:
            run = self.current(db)
            if not run["running"]:
                return
            tick = run["tick"]
            key = list(PROFILES)[tick % len(PROFILES)]
            import random

            rng = random.Random(run["seed"] + tick)
            scenario = rng.choice(SCENARIOS[:4]) if rng.random() < 0.18 else "normal"
            if tick % 41 == 40:
                scenario = rng.choice(("unexpected", "surge", "drift", "failures"))
            return self.ingest(db, run, key, scenario)

    def snapshot(self):
        with self.transaction(False) as db:
            run = self.current(db)
            run["conditions"] = json.loads(run["conditions"])
            rid = run["id"]
            incidents = [
                self.read_incident(r[0])
                for r in db.execute(
                    "SELECT body FROM incidents WHERE run=? ORDER BY rowid DESC", (rid,)
                )
            ]
            samples = [
                dict(id=r["id"], received_at=r["received_at"], **json.loads(r["body"]))
                for r in db.execute(
                    "SELECT id,body,received_at FROM samples WHERE run=? ORDER BY id DESC LIMIT 90",
                    (rid,),
                )
            ]
            leases = self.leases(db, rid)
            services = probe(
                "sensor", observe("sensor", "normal", 0, 0), leases, run["conditions"]
            )["service_health"]
            devices = [
                dict(
                    id=k,
                    name=p.device.name,
                    category=p.category,
                    critical=p.device.critical,
                    condition=run["conditions"].get(k, 1),
                    policies=[a for d, a in leases if d == k],
                )
                for k, p in PROFILES.items()
            ]
            audit = [
                dict(r) | {"details": json.loads(r["details"])}
                for r in db.execute(
                    "SELECT * FROM audit WHERE run=? ORDER BY seq DESC LIMIT 100",
                    (rid,),
                )
            ]
            return dict(
                run=run,
                telemetry=samples,
                incidents=sorted(incidents, key=lambda i: -i["priority"]["score"]),
                devices=devices,
                services=services,
                audit=audit,
            )

    def response_evidence(self, incident_id, run_id=None):
        with self.transaction(False) as db:
            rid = self.current(db)["id"] if run_id is None else run_id
            if not db.execute("SELECT 1 FROM incidents WHERE id=? AND run=?", (incident_id, rid)).fetchone():
                raise KeyError("Incident not found in the selected run")
            rows = db.execute(
                """SELECT g.id,g.run,g.state,g.body FROM response_group_members AS m
                   JOIN response_groups AS g ON g.id=m.group_id
                   WHERE m.owner=? AND g.run=? ORDER BY g.rowid DESC""",
                (incident_id, rid),
            )
            groups = []
            for row in rows:
                body = json.loads(row["body"])
                groups.append({
                    "group_id": row["id"], "run": row["run"], "state": row["state"],
                    "incident_ids": body["incident_ids"], "actions": body["actions"],
                    "approval": body.get("approval"), "verification": body.get("verification"),
                    "verified_at": body.get("verified_at"), "rollback": body.get("rollback"),
                    "interlock": body.get("interlock", []),
                })
            return {"groups": groups}

    def timeline(self, id, run_id=None):
        with self.transaction(False) as db:
            rid = self.current(db)["id"] if run_id is None else run_id
            row = db.execute(
                """SELECT i.body,s.received_at AS receipt FROM incidents AS i
                   LEFT JOIN samples AS s ON s.id=json_extract(i.body, '$.last_sample') AND s.run=i.run AND s.device=i.device
                   WHERE i.id=? AND i.run=?""",
                (id, rid),
            ).fetchone()
            if row is None:
                raise KeyError("Incident not found in the selected run")
            inc = self.read_incident(row["body"])
            if row["receipt"] is not None:
                inc["received_at"] = row["receipt"]
            return dict(
                incident=inc,
                events=[
                    dict(r) | {"details": json.loads(r["details"])}
                    for r in db.execute(
                        "SELECT * FROM audit WHERE run=? AND incident=? ORDER BY seq", (rid, id)
                    )
                ],
            )
