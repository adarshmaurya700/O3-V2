"""Local SOC API, tick scheduler and read-only server-sent event stream."""

import asyncio
from contextlib import asynccontextmanager
from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from analyst_identity import configured_actors, workflow_enabled
from campus import SERVICES, playbooks, topology
from local_runtime import database_path, runtime_path
from operations import InterlockRefusal, Store
from telemetry import PROFILES, SCENARIOS

ROOT = Path(__file__).resolve().parent
router = APIRouter(prefix="/api")
Key = Annotated[UUID, Header(alias="Idempotency-Key")]
RunId = Annotated[int, Query(ge=1, le=2**63 - 1)]
Cursor = Annotated[int, Query(ge=0, le=2**63 - 1)]
Search = Annotated[str, Query(max_length=120)]
DeviceId = Literal[
    "camera", "sensor", "lock", "temp", "air", "light", "reader", "gateway", "standby"
]
Family = Literal[
    "normal",
    "firmware",
    "workload",
    "maintenance",
    "surge",
    "unexpected",
    "failures",
    "integrity",
    "drift",
    "slow_fanout",
    "backup",
]
Severity = Literal["Critical", "High", "Medium", "Low", "Informational"]
Classification = Literal["unclassified", "threat", "benign", "false_positive"]

ALERT_TITLES = {
    "volume": "Abnormal traffic volume",
    "peers": "Unexpected peer traffic",
    "retries": "Repeated connection failures",
    "integrity": "Heartbeat integrity fault",
    "behaviour": "Unusual device behaviour",
}
CLASSIFICATION_LABELS = {
    "unclassified": "Unclassified",
    "threat": "Confirmed threat",
    "benign": "Benign activity",
    "false_positive": "False positive",
}
DEVICE_NAMES = {key: profile.device.name for key, profile in PROFILES.items()}


@lru_cache(maxsize=1)
def store():
    analyst = workflow_enabled()
    filename = "analyst.sqlite" if analyst else "campus.sqlite"
    return Store(database_path(filename), analyst=analyst)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Injection(Input):
    device: DeviceId
    scenario: Family


class Condition(Input):
    device: DeviceId
    capacity: float = Field(ge=0, le=1, allow_inf_nan=False)


class Reset(Input):
    seed: int = Field(default=2027, ge=0, le=2147483647)


class IncidentSet(Input):
    incident_ids: list[str] = Field(min_length=1, max_length=3)


class CaseChange(Input):
    action: Literal["claim", "classify", "note", "escalate", "resolve"]
    version: int = Field(ge=0)
    classification: Literal["threat", "benign", "false_positive"] | None = None
    note: str | None = Field(default=None, max_length=2000)


class InvestigationInput(Input):
    run_id: int = Field(ge=1, le=2**63 - 1)


class ResponseDecision(IncidentSet):
    plan_id: str | None = Field(default=None, min_length=32, max_length=32)
    note: str | None = Field(default=None, max_length=2000)


class Remediation(Input):
    evidence: Literal[
        "synthetic_cleanup",
        "credential_rotation",
        "firmware_restored",
    ]


class ArenaJobInput(Input):
    suite: Literal["quick", "comprehensive"] = "quick"
    seed: int = Field(default=2027, ge=0, le=2147483647)
    count: int | None = Field(default=None, ge=1, le=1000)
    families: list[str] | None = Field(default=None, min_length=1, max_length=22)


class ArenaReplayInput(Input):
    scenario_id: str = Field(min_length=1, max_length=100)


@asynccontextmanager
async def lifespan(app):
    import logging
    from arena import ArenaJobs

    arena_jobs = await run_in_threadpool(
        lambda: ArenaJobs(runtime_path("O3V2_ARENA_REPORTS_DIR", "arena/reports"), store=store())
    )
    app.state.arena_jobs = arena_jobs

    async def clock():
        while True:
            await asyncio.sleep(1)
            try:
                await run_in_threadpool(store().advance)
            except Exception:
                logging.getLogger("o3.clock").exception("Telemetry window failed")

    task = asyncio.create_task(clock())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            await run_in_threadpool(arena_jobs.shutdown)


def command(op, body, key, request):
    try:
        actor = getattr(request.state, "actor", None)
        lead = next((item.username for item in configured_actors() if item.role == "lead"), None) if op == "case" else None
        return store().command(op, body, str(key), actor=actor, lead_username=lead)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except InterlockRefusal as e:
        return JSONResponse({"detail": str(e), "interlock": e.decision}, status_code=409)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/session")
def session(request: Request):
    return {
        "mode": "analyst" if workflow_enabled() else "simulation",
        "actor": getattr(request.state, "actor", None),
    }


@router.get("/snapshot")
def snapshot():
    return store().snapshot()


@router.get("/devices")
def devices():
    return store().snapshot()["devices"]


@router.get("/runs")
def runs():
    with store().transaction(False) as db:
        current = Store.current(db)["id"]
        return [dict(row) | {"current": row["id"] == current} for row in db.execute(
            "SELECT id,seed,tick FROM runs ORDER BY id DESC"
        )]


def selected_run(db, run):
    if run is None:
        return Store.current(db)["id"]
    if db.execute("SELECT 1 FROM runs WHERE id=?", (run,)).fetchone() is None:
        raise HTTPException(404, "Run not found")
    return run


def add_search(conditions, args, query, text, *field_labels):
    query = query.strip().lower()
    if not query:
        return
    matches = [f"instr(lower({text}), ?) > 0"]
    args.append(query)
    for field, labels in field_labels:
        keys = [key for key, label in labels.items() if query in label.lower()]
        if keys:
            matches.append(f"{field} IN ({','.join('?' for _ in keys)})")
            args.extend(keys)
    conditions.append("(" + " OR ".join(matches) + ")")


@router.get("/telemetry")
def telemetry(
    device: DeviceId | None = None,
    after: Cursor = 0,
    limit: int = Query(100, ge=1, le=500),
    run: RunId | None = None,
    flagged: bool | None = None,
    q: Search = "",
):
    conditions = ["run=?", "id>?", "(? IS NULL OR device=?)", "(? IS NULL OR flagged=?)"]
    with store().transaction(False) as db:
        args = [selected_run(db, run), after, device, device, flagged, flagged]
        add_search(
            conditions, args, q,
            "id || ' ' || device || ' ' || coalesce(scenario, '') || ' ' || coalesce(json_extract(body, '$.protocol'), '')",
            ("device", DEVICE_NAMES),
        )
        rows = db.execute(
            "SELECT id,tick,body,flagged,received_at,replayed_from FROM samples WHERE "
            + " AND ".join(conditions) + " ORDER BY id LIMIT ?",
            (*args, limit),
        )
        return [
            dict(
                **json.loads(r["body"]),
                id=r["id"],
                ingest_tick=r["tick"],
                flagged=bool(r["flagged"]),
                received_at=r["received_at"],
                replayed_from=r["replayed_from"],
            )
            for r in rows
        ]


@router.get("/incidents")
def incidents(
    request: Request,
    run: RunId | None = None,
    after: Cursor = 0,
    limit: int = Query(50, ge=1, le=100),
    sort: Literal["newest", "oldest"] = "newest",
    device: DeviceId | None = None,
    severity: Severity | None = None,
    response: str | None = Query(None, max_length=64),
    case_status: Literal["new", "investigating", "escalated", "resolved"] | None = None,
    classification: Classification | None = None,
    owner: Literal["mine", "unassigned"] | None = None,
    q: Search = "",
):
    cases = store()
    conditions = ["i.run=?"]
    case_state = "coalesce(json_extract(i.body, '$.case.status'), 'new')"
    verdict = "coalesce(json_extract(i.body, '$.case.classification'), 'unclassified')"
    assignee = "coalesce(json_extract(i.body, '$.case.assignee'), '')"
    with cases.transaction(False) as db:
        args = [selected_run(db, run)]
        # Case updates keep their original rowid, so correlation cannot move a case across a cursor.
        if after:
            conditions.append("i.rowid<?" if sort == "newest" else "i.rowid>?")
            args.append(after)
        for field, value in (
            ("i.device", device), ("json_extract(i.body, '$.priority.level')", severity),
            ("i.status", response), (case_state, case_status), (verdict, classification),
        ):
            if value is not None:
                conditions.append(f"{field}=?")
                args.append(value)
        if owner == "mine":
            actor = getattr(request.state, "actor", None)
            if actor is None:
                return []
            conditions.append(f"{assignee}=?")
            args.append(actor.username)
        elif owner == "unassigned":
            conditions.append(f"{assignee}=''")
        add_search(
            conditions, args, q,
            "i.id || ' ' || i.device || ' ' || i.kind || ' ' || replace(i.status, '_', ' ')"
            " || ' ' || coalesce(json_extract(i.body, '$.priority.level'), '')"
            f" || ' ' || {case_state} || ' ' || {verdict} || ' ' || {assignee}",
            ("i.device", DEVICE_NAMES), ("i.kind", ALERT_TITLES), (verdict, CLASSIFICATION_LABELS),
        )
        direction = "DESC" if sort == "newest" else "ASC"
        rows = db.execute(
            """SELECT i.rowid AS seq,i.body,
                      coalesce(s.received_at, json_extract(i.body, '$.received_at')) AS receipt
               FROM incidents AS i
               LEFT JOIN samples AS s ON s.id=json_extract(i.body, '$.last_sample') AND s.run=i.run AND s.device=i.device
               WHERE """ + " AND ".join(conditions) + f" ORDER BY i.rowid {direction} LIMIT ?",
            (*args, limit),
        )
        return [
            cases.read_incident(row["body"]) | {"seq": row["seq"], "received_at": row["receipt"]}
            for row in rows
        ]


def serialize_alert(row):
    category = row["category"]
    return dict(row) | {
        "title": ALERT_TITLES.get(category, category.replace("_", " ").capitalize()),
        "detection": json.loads(row["detection"]),
    }


@router.get("/alerts")
def alerts(
    after: Cursor = 0,
    limit: int = Query(50, ge=1, le=100),
    device: DeviceId | None = None,
    incident_id: str | None = Query(None, max_length=64),
    service: str | None = Query(None, max_length=64),
    severity: Severity | None = None,
    q: Search = "",
    run: RunId | None = None,
):
    if service is not None and service not in SERVICES:
        raise HTTPException(422, "Unknown campus service")
    conditions = ["run=?", "seq>?"]
    with store().transaction(False) as db:
        args = [selected_run(db, run), after]
        for column, value in (("device", device), ("incident_id", incident_id), ("severity", severity)):
            if value is not None:
                conditions.append(f"{column}=?")
                args.append(value)
        if service is not None:
            conditions.append(
                """EXISTS (SELECT 1 FROM incidents AS linked,
                           json_each(linked.body, '$.priority.downstream') AS dependency
                           WHERE linked.id=alerts.incident_id AND linked.run=alerts.run AND dependency.value=?)"""
            )
            args.append(service)
        add_search(
            conditions, args, q,
            "id || ' ' || incident_id || ' ' || device || ' ' || category || ' ' || reason",
            ("device", DEVICE_NAMES), ("category", ALERT_TITLES),
        )
        rows = db.execute(
            "SELECT * FROM alerts WHERE " + " AND ".join(conditions) + " ORDER BY seq LIMIT ?",
            (*args, limit),
        )
        return [serialize_alert(row) for row in rows]


@router.get("/alerts/{id}")
def alert_detail(id: str, run: RunId | None = None):
    with store().transaction(False) as db:
        rid = selected_run(db, run)
        row = db.execute("SELECT * FROM alerts WHERE run=? AND id=?", (rid, id)).fetchone()
        if row is None:
            raise HTTPException(404, "Alert not found in the selected run")
        sample = db.execute(
            "SELECT * FROM samples WHERE run=? AND id=? AND device=?",
            (rid, row["sample_id"], row["device"]),
        ).fetchone()
        observation = None if sample is None else dict(
            **json.loads(sample["body"]), id=sample["id"], received_at=sample["received_at"],
            flagged=bool(sample["flagged"]), replayed_from=sample["replayed_from"],
        )
        return {"alert": serialize_alert(row), "sample": observation}


@router.get("/audit")
def audit(
    after: Cursor = 0,
    limit: int = Query(100, ge=1, le=500),
    run: RunId | None = None,
    event: str | None = Query(None, max_length=64),
    incident_id: str | None = Query(None, max_length=64),
    q: Search = "",
):
    with store().transaction(False) as db:
        conditions = ["run=?", "seq>?", "(? IS NULL OR event=?)", "(? IS NULL OR incident=?)"]
        args = [selected_run(db, run), after, event, event, incident_id, incident_id]
        add_search(
            conditions, args, q,
            "seq || ' ' || event || ' ' || replace(event, '_', ' ') || ' ' || coalesce(incident, '') || ' ' || coalesce(details, '')",
        )
        rows = db.execute(
            "SELECT * FROM audit WHERE " + " AND ".join(conditions) + " ORDER BY seq LIMIT ?",
            (*args, limit),
        )
        return [dict(r) | {"details": json.loads(r["details"])} for r in rows]


@router.get("/incidents/{id}/candidates")
def candidates(id: str, run: RunId | None = None):
    return incident(id, run)["incident"]["candidates"]


@router.get("/incidents/{id}/verification")
def verification(id: str, run: RunId | None = None):
    record = incident(id, run)["incident"]
    return {
        k: record.get(k)
        for k in (
            "state",
            "verification",
            "rollback_verification",
            "recovery_verification",
            "temporal_verification",
            "remediation",
            "foresight_plan",
            "joint_group",
        )
    }


@router.get("/incidents/{id}/response-evidence")
def response_evidence(id: str, run: RunId | None = None):
    try:
        return store().response_evidence(id, run)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/topology")
def dependencies():
    return topology()


@router.get("/playbooks")
def catalog():
    return playbooks()


@router.get("/scenarios")
def options():
    return dict(devices=list(PROFILES), scenarios=SCENARIOS)


@router.get("/incidents/{id}")
def incident(id: str, run: RunId | None = None):
    try:
        return store().timeline(id, run)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/inject")
def inject(body: Injection, key: Key, request: Request):
    return command("inject", body.model_dump(), key, request)


@router.post("/condition")
def condition(body: Condition, key: Key, request: Request):
    return command("condition", body.model_dump(), key, request)


@router.post("/reset")
def reset(body: Reset, key: Key, request: Request):
    return command("reset", body.model_dump(), key, request)


@router.post("/simulation/{op}")
def simulation(op: Literal["start", "pause"], key: Key, request: Request):
    return command(op, {}, key, request)


@router.post("/incidents/{id}/remediate")
def remediate(id: str, body: Remediation, key: Key, request: Request):
    return command("remediate", {"id": id, **body.model_dump()}, key, request)


@router.post("/incidents/{id}/case")
def case_change(id: str, body: CaseChange, key: Key, request: Request):
    if not workflow_enabled():
        raise HTTPException(404, "Analyst workflow is disabled")
    return command("case", {"id": id, **body.model_dump()}, key, request)


@router.post("/incidents/{id}/investigate")
def investigate_incident(id: str, body: InvestigationInput, key: Key, request: Request):
    from gateway_investigation import investigate

    if not workflow_enabled():
        raise HTTPException(404, "Analyst workflow is disabled")
    actor = getattr(request.state, "actor", None)
    if actor is None:
        raise HTTPException(403, "Sign in as an analyst or lead")
    try:
        return investigate(store(), id, body.run_id, actor, str(key))
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/incidents/{id}/{op}")
def change(id: str, op: Literal["recover", "rollback", "replay"], key: Key, request: Request):
    return command(op, {"id": id}, key, request)


@router.get("/foresight/model")
def foresight_model():
    from foresight import model_report

    return model_report()


@router.post("/foresight/plan")
def foresight_plan(body: IncidentSet, request: Request):
    try:
        return store().foresight_plan(
            body.incident_ids, getattr(request.state, "actor", None),
            review_only=getattr(request.state, "review_only", False),
        )
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/foresight/apply")
def foresight_apply(body: ResponseDecision, key: Key, request: Request):
    return command("joint_apply", body.model_dump(exclude_none=True), key, request)


@router.post("/foresight/reject")
def foresight_reject(body: ResponseDecision, key: Key, request: Request):
    if not workflow_enabled():
        raise HTTPException(404, "Analyst workflow is disabled")
    if not body.plan_id or not body.note:
        raise HTTPException(422, "A reviewed plan and decision reason are required")
    return command("joint_reject", body.model_dump(), key, request)


@router.post("/foresight/groups/{group_id}/rollback")
def foresight_rollback(group_id: str, key: Key, request: Request):
    return command("joint_rollback", {"group_id": group_id}, key, request)


@router.get("/arena/families")
def arena_families():
    from arena import FAMILY_CATALOG, scenario_families

    return {
        "families": scenario_families(),
        "quick_default_count": 12,
        "comprehensive_default_count": 120,
        "maximum_count": 1000,
        "production_detector_changed": False,
    }


@router.get("/arena/jobs")
def arena_history(request: Request, limit: int = Query(50, ge=1, le=100)):
    return request.app.state.arena_jobs.history(limit)


@router.get("/arena/jobs/latest")
def arena_latest(request: Request):
    try:
        return request.app.state.arena_jobs.latest()
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/arena/summary/latest")
def arena_summary_latest(request: Request):
    try:
        latest = request.app.state.arena_jobs.latest()
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    result = latest.get("result")
    if result is None:
        return {
            "id": latest["id"],
            "status": latest["status"],
            "progress": latest["progress"],
            "total": latest["total"],
            "response_comparison": None,
            "temporal_detector": None,
        }
    detection = result["detection_study"]
    return {
        "id": latest["id"],
        "status": latest["status"],
        "suite": result["suite"],
        "seed": result["seed"],
        "completed_scenarios": result["completed_scenarios"],
        "manifest_sha256": result["manifest_sha256"],
        "response_comparison": result["response_comparison"],
        "temporal_detector": {
            "held_out_family_metrics": detection["held_out_family_metrics"],
            "known_profile_seed_summary": detection["known_profile_seed_summary"],
            "unseen_profile_seed_summary": detection["unseen_profile_seed_summary"],
            "split": detection["split"],
            "production_detector_changed": detection["production_detector_changed"],
        },
    }


@router.post("/arena/jobs")
def arena_start(body: ArenaJobInput, request: Request):
    from arena import FAMILY_CATALOG

    if body.families and any(family not in FAMILY_CATALOG for family in body.families):
        raise HTTPException(422, "Unknown Arena family")
    try:
        return request.app.state.arena_jobs.start(
            suite=body.suite,
            seed=body.seed,
            count=body.count,
            families=body.families,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/arena/jobs/{job_id}")
def arena_job(job_id: str, request: Request):
    try:
        return request.app.state.arena_jobs.snapshot(job_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/arena/jobs/{job_id}/cancel")
def arena_cancel(job_id: str, request: Request):
    try:
        return request.app.state.arena_jobs.cancel(job_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/arena/jobs/{job_id}/replay")
def arena_replay(job_id: str, body: ArenaReplayInput, request: Request):
    try:
        return request.app.state.arena_jobs.replay(job_id, body.scenario_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/arena/jobs/{job_id}/retry")
def arena_retry(job_id: str, request: Request):
    try:
        return request.app.state.arena_jobs.retry(job_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/arena/jobs/{job_id}/export")
def arena_export(job_id: str, request: Request, format: Literal["json", "csv"] = "json"):
    try:
        body, media_type = request.app.state.arena_jobs.export(job_id, format)
        suffix = "json" if format == "json" else "csv"
        return PlainTextResponse(
            body,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{job_id}.{suffix}"'},
        )
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/benchmark")
def results():
    path = ROOT / "results" / "benchmark.json"
    if not path.exists():
        raise HTTPException(503, "Run python study.py to generate the benchmark")
    return FileResponse(path, media_type="application/json")


@router.get("/events")
async def events(request: Request):
    async def stream():
        last = None
        while not await request.is_disconnected():
            state = await run_in_threadpool(store().snapshot)
            token = (
                state["run"]["id"],
                state["run"]["tick"],
                state["run"]["running"],
                state["audit"][0]["seq"] if state["audit"] else 0,
            )
            if token != last:
                yield (
                    "event: snapshot\ndata: "
                    + json.dumps(state, separators=(",", ":"))
                    + "\n\n"
                )
                last = token
            else:
                yield ": heartbeat\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )
