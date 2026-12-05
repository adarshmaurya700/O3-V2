from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import Literal
from analyst_identity import workflow_enabled
from o3 import DEVICES, benchmark
from graph_lab import GraphLab, graph_benchmark
from graph_engine import topology
from console_api import ROOT, lifespan, router, store
from deployment_access import configure_demo_access
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse

app=FastAPI(title='O3 — Intelligent IoT Security Operations Center', lifespan=lifespan)
app.include_router(router)
configure_demo_access(app, ROOT / "frontend/out/index.html")


@app.get("/healthz", include_in_schema=False)
def healthz():
    with store().transaction(write=False) as db:
        db.execute("SELECT 1").fetchone()
    return {"status": "ok", "project": "O3-V2"}

lab=GraphLab()
class Scenario(BaseModel):
    device_id: Literal['camera','sensor','lock']
    scenario: Literal['normal','surge','unexpected','failures']

@app.get('/devices')
def devices(): return list(DEVICES.values())
@app.post('/incidents')
def run(body: Scenario):
    if workflow_enabled():
        raise HTTPException(404, "Legacy simulation is unavailable in analyst mode")
    return lab.run(body.device_id,body.scenario)
@app.get('/incidents')
def incidents(): return list(lab.incidents.values())
@app.get('/audit')
def audit(): return lab.audit
@app.post('/incidents/{id}/recover')
def recover(id:str):
    if workflow_enabled():
        raise HTTPException(404, "Legacy simulation is unavailable in analyst mode")
    try: return lab.recover(id)
    except KeyError: raise HTTPException(404,'Incident not found')
    except ValueError as e: raise HTTPException(409,str(e))
@app.get('/benchmark')
def metrics(): return benchmark()

@app.get("/topology")
def graph(): return topology()
@app.get("/graph-benchmark")
def graph_metrics(): return graph_benchmark()

# v0.2 endpoints above remain available for reproduction. The campus console uses /api.
if (ROOT / "frontend/out/index.html").exists():
    app.mount("/", StaticFiles(directory=ROOT / "frontend/out", html=True), name="console")
else:
    @app.get("/", response_class=HTMLResponse)
    def build_instructions():
        return '<h1>O3 campus API</h1><p>Build the console with <code>cd frontend</code> and <code>npm ci &amp;&amp; npm run build</code>, then restart the API.</p><a href="/docs">Open API documentation</a>'
