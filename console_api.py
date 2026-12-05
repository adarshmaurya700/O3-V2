"""Local SOC API, tick scheduler and read-only server-sent event stream."""

import asyncio
from contextlib import asynccontextmanager
from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from analyst_identity import configured_actors, workflow_enabled
from campus import playbooks, topology
from local_runtime import database_path
from operations import Store
from telemetry import PROFILES, SCENARIOS

ROOT = Path(__file__).resolve().parent
router = APIRouter(prefix="/api")
Key = Annotated[UUID, Header(alias="Idempotency-Key")]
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


def command(op, body, key, request):
    try:
        actor = getattr(request.state, "actor", None)
        lead = next((item.username for item in configured_actors() if item.role == "lead"), None) if op == "case" else None
        return store().command(op, body, str(key), actor=actor, lead_username=lead)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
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


@router.get("/telemetry")
def telemetry(
    device: DeviceId | None = None,
    after: int = 0,
    limit: int = Query(100, ge=1, le=500),
):
    with store().transaction(False) as db:
        rid = store().current(db)["id"]
        rows = db.execute(
            """SELECT id,tick,body,flagged,received_at,replayed_from FROM samples WHERE run=? AND id>?
            AND (? IS NULL OR device=?) ORDER BY id LIMIT ?""",
            (rid, after, device, device, limit),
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
def ranked():
    return store().snapshot()["incidents"]


@router.get("/alerts")
def alerts():
    return [
        dict(
            id=i["id"],
            device=i["device"],
            priority=i["priority"],
            detection=i["detection"],
            related_observations=i["count"],
            state=i["state"],
        )
        for i in ranked()
    ]


@router.get("/audit")
def audit(after: int = 0, limit: int = Query(100, ge=1, le=500)):
    with store().transaction(False) as db:
        rows = db.execute(
            "SELECT * FROM audit WHERE run=? AND seq>? ORDER BY seq LIMIT ?",
            (store().current(db)["id"], after, limit),
        )
        return [dict(r) | {"details": json.loads(r["details"])} for r in rows]


@router.get("/incidents/{id}/candidates")
def candidates(id: str):
    return incident(id)["incident"]["candidates"]


@router.get("/incidents/{id}/verification")
def verification(id: str):
    record = incident(id)["incident"]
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
def incident(id: str):
    try:
        return store().timeline(id)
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
        return store().foresight_plan(body.incident_ids, getattr(request.state, "actor", None))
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


@router.get("/arena/jobs/latest")
def arena_latest():
    from arena import jobs

    try:
        return jobs.latest()
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/arena/summary/latest")
def arena_summary_latest():
    from arena import jobs

    try:
        latest = jobs.latest()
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
def arena_start(body: ArenaJobInput):
    from arena import FAMILY_CATALOG, jobs

    if body.families and any(family not in FAMILY_CATALOG for family in body.families):
        raise HTTPException(422, "Unknown Arena family")
    try:
        return jobs.start(
            suite=body.suite,
            seed=body.seed,
            count=body.count,
            families=body.families,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/arena/jobs/{job_id}")
def arena_job(job_id: str):
    from arena import jobs

    try:
        return jobs.snapshot(job_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/arena/jobs/{job_id}/cancel")
def arena_cancel(job_id: str):
    from arena import jobs

    try:
        return jobs.cancel(job_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/arena/jobs/{job_id}/replay")
def arena_replay(job_id: str, body: ArenaReplayInput):
    from arena import jobs

    try:
        return jobs.replay(job_id, body.scenario_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/arena/jobs/{job_id}/export")
def arena_export(job_id: str, format: Literal["json", "csv"] = "json"):
    from arena import jobs

    try:
        body, media_type = jobs.export(job_id, format)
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
