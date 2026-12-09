# O3 V2 Phase 1A report

6 December 2026 · GENISYS 2027 · Problem Statement 06, Sentinel

## What changed

The console now groups work by Security Operations, Response, Evaluation and Administration. The default light theme uses neutral surfaces, a restrained blue accent, compact controls and status labels with text. The sidebar collapses on desktop and opens on demand on mobile. Theme and sidebar preferences are stored in the browser. The design takes the queue, case editing and evidence inspection patterns from the supplied references and uses O3’s own layout and branding.

- **Security Operations** includes Overview, Incidents, Alerts, Log Explorer and Assets & Network Topology. Incident queue rows separate signal severity and operational priority from case status and response state. Operators can search and sort the queue, filter it by available fields and open a specific case. An address such as `/#investigation?incident=O3-…` keeps the selected ID on refresh and can be shared with another authenticated analyst on the same local service.
- **Incident workspace** includes alert information, affected assets, detector evidence, stored synthetic telemetry, a timeline, attributed analyst notes, response planning and recovery. A right-hand case panel uses the existing claim, classification, notes, escalation and resolution commands. On narrow screens the panel stacks, with a shortcut to its heading.
- **Evidence and audit** distinguish simulated event time, actual telemetry receipt time and recorded analyst action time in UTC. Older missing values appear as unavailable. Alerts are summaries of incidents. The evidence drawer shows available model and rules scores, deviations, the stored observation and a link to its case. Log Explorer pages through simulator windows. Audit History pages through recorded activity in the current run.
- **Response** includes Action Center, Horizon and Playbooks. Horizon uses the existing Foresight engine and presents the current and proposed controls, candidate residual risk, affected services, floors and 15-, 30- and 60-second simulated forecasts with nominal uncertainty intervals. A blocked plan shows its rejection reasons. Approval remains with the permitted owner of a current plan. Playbooks retains simulated remediation, recovery and rollback.
- **Evaluation** separates historical ML Analytics from current Crucible runs. Crucible uses the existing Arena engine and its 22-family catalog. It supports quick and comprehensive configurations, optional case count and family selection, progress, cooperative cancellation, comparative policy outcomes, failed cases, replay and JSON/CSV export.
- **Administration and simulation** show the authenticated analyst or lead when configured. Session settings expose browser appearance preferences. The separate Simulation lab contains seed, injection, replay and campus conditions controls. Simulation-mode automatic response and analyst-mode approval remain distinct.

## Files modified

- Shell, routes and design tokens in [page.tsx](../frontend/app/page.tsx), [layout.tsx](../frontend/app/layout.tsx), [enterprise.css](../frontend/app/enterprise.css) and [types.ts](../frontend/app/types.ts).
- Operational overview, graph and inventory in [overview.tsx](../frontend/app/overview.tsx), [topology.tsx](../frontend/app/topology.tsx), [topology.css](../frontend/app/topology.css) and [operations-views.tsx](../frontend/app/operations-views.tsx).
- Incident triage, workspace and case workflow in [incident-views.tsx](../frontend/app/incident-views.tsx), [incident-workspace.css](../frontend/app/incident-workspace.css) and [case-workflow.tsx](../frontend/app/case-workflow.tsx).
- Forecast, recovery and evaluation in [horizon.tsx](../frontend/app/horizon.tsx), [horizon.css](../frontend/app/horizon.css), [lab-views.tsx](../frontend/app/lab-views.tsx), [lab-views.css](../frontend/app/lab-views.css), [analytics.tsx](../frontend/app/analytics.tsx) and [analytics.css](../frontend/app/analytics.css).
- Browser regressions in [console.cjs](../frontend/tests/console.cjs) and [analyst.cjs](../frontend/tests/analyst.cjs).

## Before and after

Chrome captured the desktop comparison at 1440 × 960 from the Phase 0 static build and Phase 1A static export. Both used the same dedicated local SQLite fixture, seed 2027, five simulator-generated incidents, and an analyst-owned camera case with a stored classification and attributed note. The mobile capture is 390 × 844.

**Incident queue before Phase 1A**

![Phase 0 incident queue](phase-1a/before-incident-queue.png)

**Incident queue after Phase 1A**

![Phase 1A incident queue](phase-1a/after-incident-queue.png)

**Investigation before Phase 1A**

![Phase 0 incident investigation](phase-1a/before-incident-workspace.png)

**Investigation after Phase 1A**

![Phase 1A case workspace](phase-1a/after-incident-workspace.png)

Additional captures show the overview, alert evidence drawer, Horizon forecast, mobile investigation and a completed Crucible evaluation. [Overview](phase-1a/after-overview.png) · [Alert evidence](phase-1a/after-alert-evidence.png) · [Horizon](phase-1a/after-horizon.png) · [Mobile investigation](phase-1a/after-mobile-workspace.png) · [Crucible](phase-1a/after-crucible.png)

## Existing behavior preserved

FastAPI, Python, the V2 SQLite database, static Next.js export, same-origin REST and EventSource, React Flow and Recharts remain in use. Case versions, ownership, role permissions, command idempotency, service floors, independent simulated readback and conservative rollback are enforced by the original backend. The browser regression suite exercises the redesigned routes while retaining its prior checks for authentication, response, recovery, replay and mobile layout.

## Verification

Run from the V2 root in PowerShell using the Phase 0 environment. The browser checks serve the built static export with an isolated local fixture and Chrome.

```powershell
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run typecheck
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe browser_check.py
.\.venv\Scripts\python.exe browser_check.py --protected
.\.venv\Scripts\python.exe browser_check.py --analyst
```

- **Build and type checking passed.** Next.js produced a static export at `frontend/out`. FastAPI served it on loopback. `/healthz` identified the service as O3-V2 and the session and snapshot endpoints returned HTTP 200 against the local V2 SQLite database. [Open the local console](http://127.0.0.1:8027/)
- **Backend regression passed, 54 of 54 tests.** This includes isolation, request permissions, case and plan versions, idempotency, joint response and rollback, recovery, and timestamp compatibility.
- **All three Chrome browser suites passed.** Plain and protected runs checked navigation, a case link after refresh, live SSE, alert evidence and focus restoration, timestamps, a Horizon preview, recovery, rollback, Crucible execution, both export formats and digest-matched replay. The protected run kept its authenticated cookie session. The analyst run checked an authenticated two-person handoff, classification, notes, wrong-owner and stale-plan rejections, approval of a two-device plan, verification, rollback and matching audit history.
- **Visual inspection passed at 1440 × 960 and 390 × 844.** The incident workspace, queue, overview, evidence drawer and forecast fit without page-level overflow. Dense grids scroll inside their own containers. Sampled text contrast ranged from 5.49:1 to 14.69:1 across the inspected light and dark surfaces. The captured seed-2027 Crucible quick suite completed 12 cases and displayed its observed policy failures.
- **Isolation check passed.** Both V1 worktrees had clean Git status at `c60d1c3` and `0f86d07`. All edits and runtime work took place in the local V2 repository, which has no remote. The hosting and public review links were untouched.

## Backend limits and remaining UI issues

- Alert summaries follow the incident lifecycle. They have no independent identity, disposition, deduplication history or alert-specific owner. Synthetic observation windows support evidence inspection. Raw endpoint logs, packets and external ingestion are outside the available data.
- Incident and record exploration targets the current run. A case link to an incident from a previous run shows that it is unavailable in the current run. Search in Log Explorer and Audit History applies to the displayed page. The incident queue uses the current snapshot and horizontal scrolling on narrow screens.
- Action Center summarizes recorded results and links to the existing approval and recovery workflows. It has no independent task queue. Analyst and lead identities come from local configuration. Audit rows are ordinary SQLite records and historical timestamps can be unknown.
- Horizon estimates apply to the synthetic campus. Forecast ranges and preflight safety are distinct from post-action verification. A feasible preview can still disagree with actual simulated readback. The forecast matrix scrolls horizontally on narrow screens.
- Crucible’s active job index is in process memory. Restarting the service can leave files on disk without a job available to the console. The compact queue and forecast layouts were checked in Chrome. A full assistive-technology review and cross-browser certification remain open.

## Phase 1B priorities

1. Give alert events an independent identity and explicit links to cases. Define deduplication, disposition, retention, indexing and access checks before changing the queue or drawer to use the new lifecycle.
2. Add scoped search and pagination across historical records. Preserve time provenance and display which run owns the record. Establish how an authorized operator can open historical incidents read-only.
3. Persist evaluation job progress and replay provenance across restarts. Bound concurrent work and add coverage for interrupted jobs and exports.
4. Define durable case and response evidence before adding agent orchestration. Keep approvals, verification and rollback transactionally bound to the reviewed plan and validate those boundaries in the existing local simulation.
