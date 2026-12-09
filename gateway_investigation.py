"""Evidence-driven preview of a simulated gateway incident for analyst review."""

from dataclasses import dataclass, field
import json
from time import monotonic
from typing import Literal, NotRequired, TypedDict
from uuid import uuid4

from analyst_cases import actor_details, case_state, require_owner
from campus import SERVICES
from operations import pack
from telemetry import WINDOW


MAX_EVIDENCE_AGE_TICKS = 60 // WINDOW
PREVIEW_BUDGET_SECONDS = 20
POLICY_VERSION = "gateway-investigation-1"

State = Literal["proposed_plan", "insufficient_evidence", "human_review"]


class Observation(TypedDict):
    kind: Literal["observation"]
    run_id: int
    device: str
    sample_id: int
    alert_id: str | None
    incident_id: str | None
    flagged: bool | None
    tick: int
    simulated_at: str | None
    received_at: str | None


class Topology(TypedDict):
    kind: Literal["topology"]
    service: str
    redundant_devices: list[str]


class Step(TypedDict):
    stage: Literal[
        "primary_observation", "redundant_path", "backup_observation",
        "plan_revision", "horizon_preview", "conclusion",
    ]
    message: str
    evidence: list[Observation | Topology]
    incident_ids: NotRequired[list[str]]
    case_version: NotRequired[int]
    preview_status: NotRequired[State]
    model_version: NotRequired[str]
    forecast_method: NotRequired[str]
    context_revision: NotRequired[str]


@dataclass
class Scan:
    primary: Observation | None
    other_device: str
    incident_ids: list[str]
    steps: list[Step] = field(default_factory=list)
    backup: Observation | None = None
    reason: str = ""
    revision: str | None = None


def _observation(db, run_id, device, sample_id=None) -> Observation | None:
    rows = """SELECT s.run AS run_id,s.device,s.id AS sample_id,s.flagged,s.tick,
                     s.received_at,json_extract(s.body,'$.time') AS simulated_at,
                     a.id AS alert_id,a.incident_id
              FROM samples s LEFT JOIN alerts a ON a.sample_id=s.id AND a.run=s.run AND a.device=s.device
              WHERE s.run=? AND s.device=? AND s.replayed_from IS NULL"""
    params = (run_id, device)
    if sample_id is not None:
        rows += " AND s.id=?"
        params += (sample_id,)
    row = db.execute(rows + " ORDER BY s.id DESC LIMIT 1", params).fetchone()
    if row is None:
        return None
    return dict(row) | {
        "kind": "observation",
        "flagged": None if row["flagged"] is None else bool(row["flagged"]),
    }


def _fresh(run, observation):
    return observation is not None and 0 <= run["tick"] - observation["tick"] <= MAX_EVIDENCE_AGE_TICKS


def _owned_current_case(store, db, incident_id, run_id, actor):
    run = store.current(db)
    if run["id"] != run_id:
        raise ValueError("Run changed or is archived. Open the case in the current run.")
    incident = store.get(db, run, incident_id)
    case = require_owner(incident, actor)
    return run, incident, case


def _scan(store, db, run, incident, case):
    device = incident["device"]
    redundant_group = next((group for group in SERVICES["backbone"][0] if device in group and len(group) == 2), None)
    if redundant_group is None:
        raise ValueError("Gateway investigation requires a modeled redundant backbone gateway")
    other_device = next(peer for peer in redundant_group if peer != device)
    primary = _observation(db, run["id"], device, incident["last_sample"])
    scan = Scan(primary, other_device, [incident["id"]])
    if (not _fresh(run, primary) or primary["flagged"] is not True
            or primary["incident_id"] not in (None, incident["id"])):
        scan.reason = "A current, flagged source observation for this gateway case is unavailable."
        return scan
    scan.steps.append({
        "stage": "primary_observation",
        "message": f"Confirmed the flagged {device} window linked to this case.",
        "evidence": [primary],
        "case_version": case["version"],
    })
    scan.steps.append({
        "stage": "redundant_path",
        "message": f"The backbone has a redundant path through {other_device}. Check its latest stored observation before choosing the preview scope.",
        "evidence": [{"kind": "topology", "service": "backbone", "redundant_devices": list(redundant_group)}],
    })
    scan.backup = backup = _observation(db, run["id"], other_device)
    if not _fresh(run, backup) or backup["flagged"] is None:
        scan.reason = f"No fresh observation confirms whether {other_device} was flagged. Request updated evidence before previewing a response."
        return scan
    flagged = backup["flagged"]
    scan.steps.append({
        "stage": "backup_observation",
        "message": f"The latest stored observation for {other_device} was {'flagged' if flagged else 'unflagged'}.",
        "evidence": [backup],
    })
    if flagged:
        related_id = backup["incident_id"]
        if related_id is None:
            scan.reason = f"The flagged {other_device} window has no linked case for a joint Horizon preview."
            return scan
        try:
            related = store.get(db, run, related_id)
        except KeyError:
            scan.reason = f"The case linked to the flagged {other_device} observation is unavailable in this run."
            return scan
        if (related["device"] != other_device or related["last_sample"] != backup["sample_id"]
                or case_state(related)["status"] == "resolved"):
            scan.reason = f"The flagged {other_device} evidence does not identify a current case for a joint Horizon preview."
            return scan
        scan.incident_ids.append(related_id)
        scan.steps.append({
            "stage": "plan_revision",
            "message": f"The flagged {other_device} observation changes the preview from one gateway to both redundant paths.",
            "evidence": [backup],
            "incident_ids": scan.incident_ids.copy(),
        })
    scan.revision = store._plan_revision(db, run, scan.incident_ids)
    return scan


def _evidence_changed(store, db, run, scan):
    latest = _observation(db, run["id"], scan.other_device)
    return (not _fresh(run, scan.primary) or not _fresh(run, latest)
            or latest != scan.backup or store._plan_revision(db, run, scan.incident_ids) != scan.revision)


def _cached_result(db, request_id, payload):
    entry = db.execute("SELECT payload,result FROM requests WHERE key=?", (request_id,)).fetchone()
    if entry is None:
        return None
    if entry["payload"] != payload:
        raise ValueError("Request key already used for a different command")
    return json.loads(entry["result"])


def investigate(store, incident_id, run_id, actor, request_id):
    """Append a bounded investigation trace and return a preview without an approval ID."""
    if actor is None or not store.analyst:
        raise PermissionError("Sign in as an analyst or lead to investigate a gateway case")
    started = monotonic()
    request_id = str(request_id)
    attribution = actor_details(actor)
    payload = pack(["gateway_investigation", {"run_id": run_id, "incident_id": incident_id, **attribution}])
    with store.transaction(write=False) as db:
        run, incident, case = _owned_current_case(store, db, incident_id, run_id, actor)
        cached = _cached_result(db, request_id, payload)
        if cached is not None:
            return cached
        scan = _scan(store, db, run, incident, case)

    plan = None
    requested = False
    state: State = "insufficient_evidence"
    reason = scan.reason
    stale = "The observations or response context changed during the investigation. Check the case again."
    elapsed = "The Horizon preview exceeded the investigation time budget. Review the current evidence before retrying."
    if scan.revision is not None:
        from foresight import engine

        engine()  # Warm the model before opening a read transaction for the preview.
        state = "human_review"
        with store.transaction(write=False) as db:
            run, _, _ = _owned_current_case(store, db, incident_id, run_id, actor)
            if monotonic() - started >= PREVIEW_BUDGET_SECONDS:
                reason = elapsed
            elif _evidence_changed(store, db, run, scan):
                reason = stale
            else:
                requested = True
                try:
                    plan = store._joint_plan_response(store._joint_plan(db, run, scan.incident_ids))
                except ValueError as error:
                    reason = str(error)
                else:
                    if plan["selected"] is None:
                        reason = "Horizon returned no response that satisfied its safety constraints."
                    else:
                        state = "proposed_plan"
                        reason = "Horizon returned a candidate for analyst review."

    with store.transaction() as db:
        run, _, _ = _owned_current_case(store, db, incident_id, run_id, actor)
        cached = _cached_result(db, request_id, payload)
        if cached is not None:
            return cached
        timed_out = monotonic() - started >= PREVIEW_BUDGET_SECONDS
        if plan is not None and (timed_out or _evidence_changed(store, db, run, scan)):
            reason = elapsed if timed_out else stale
            plan = None
            state = "human_review"
        evidence = [observation for observation in (scan.primary, scan.backup) if observation is not None]
        scope = "joint" if len(scan.incident_ids) > 1 else "single-gateway"
        step: Step = {
            "stage": "horizon_preview" if requested else "conclusion",
            "message": (f"Requested a {scope} Horizon preview. " if requested else "") + reason,
            "evidence": evidence,
            "incident_ids": scan.incident_ids,
            "preview_status": state,
        }
        if plan is not None:
            step.update(model_version=plan["model_version"], forecast_method=plan["forecast_method"], context_revision=scan.revision)
        scan.steps.append(step)
        investigation_id = uuid4().hex
        for item in scan.steps:
            store.log(db, run, incident_id, "investigation_step", item | attribution | {
                "investigation_id": investigation_id, "policy_version": POLICY_VERSION,
            })
        result = {
            "id": investigation_id, "incident_id": incident_id, "run_id": run_id,
            "state": state, "incident_ids": scan.incident_ids, "steps": scan.steps,
            "preview": plan,
        }
        db.execute("INSERT INTO requests VALUES(?,?,?)", (request_id, payload, pack(result)))
        return result
