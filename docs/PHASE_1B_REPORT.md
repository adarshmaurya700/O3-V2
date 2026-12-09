# O3 V2 Phase 1B · Persisted alerts and incident evidence

8 December 2026 · Local milestone 1

The Phase 1A Alerts queue now shows one record per flagged simulator observation. Two alerts can link to the same incident while keeping their own IDs, source windows, detector scores and timestamps. The existing drawer opens the exact stored observation and links to its incident. The incident’s Evidence tab links back to every alert, and the Network Explorer’s Alerts tab uses the same records for devices and dependent services.

## Storage and correlation

- [`Store.ingest`](../operations.py) stores each simulator window in `samples` and evaluates it with the existing hybrid detector. Unflagged windows appear in telemetry. For a flagged window, case correlation uses the current run, device and signal category. It reuses an eligible contained or human-review case, excluding resolved cases in analyst mode. Otherwise it creates a case through the existing response path.
- The same SQLite transaction saves the flagged window, case and alert. The `alerts` table stores the alert, run, sample and case IDs, device, signature, per-window severity, detector output, explanation, simulated event time, telemetry receipt time and alert record timestamps. A unique sample reference enforces one alert per stored observation. The existing request ledger returns the original result when a command retries with the same key. An explicit replay stores a new observation and keeps its original sample reference.
- Schema version 1 adds the alert table and its run, incident and device indexes. Existing incident IDs, case history, sample links and receipts are preserved. Pre-migration observations are left as stored telemetry because their individual detector evidence and case association can be incomplete. Legacy cases without persisted alerts show that alert evidence is unavailable. Missing source observations and receipt times are also shown as unavailable.
- Alert review status is stored separately and starts at `new`. Case status, analyst classification, and operational response state remain case fields. Review actions and historical-run alert browsing fall outside this milestone.

## API and local access

- `GET /api/alerts` lists records for the current run with a bounded cursor. Search covers alert title, category, ID, incident, device and explanation. Severity, device, incident and modeled service filters apply before pagination.
- `GET /api/alerts/{id}` returns the persisted alert and the matching source observation in the current run. It returns unavailable source evidence as `sample: null` and an unknown or out-of-run alert as HTTP 404.
- Both reads use the existing console authentication. Case editing, Horizon approval, service constraints, simulated verification and rollback continue through their existing paths. The source is synthetic feature-window telemetry and model output.

## Verification

The backend and browser tests use isolated V2 SQLite files. With seed `2027`, two camera surge windows produced two alert IDs and one incident ID. The exact creation command retried without adding a row. A fresh local API process reopened the same SQLite file and retrieved both alerts, their source windows and their case link. Case classification left alert review state unchanged. Anonymous alert reads, case edits by a non-owner and Horizon approval by a non-owner were denied.

The 57-test backend suite, frontend type check, Next.js static build and three Chrome suites passed. The Chrome suite covers the Phase 1A console on desktop and mobile, protected sessions, analyst handoff, case deep links, evidence navigation, current and stale Horizon approvals, verification, recovery, rollback and Crucible. The alert regression opens both source windows, follows the shared case link, then returns to an alert from the case’s Evidence tab.

From the V2 root in PowerShell, using the existing local dependencies and Chrome:

```powershell
Push-Location frontend
npm run build
npm run typecheck
Pop-Location
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe browser_check.py
.\.venv\Scripts\python.exe browser_check.py --protected
.\.venv\Scripts\python.exe browser_check.py --analyst
```

## Local screenshots

The screenshots use a fresh analyst-mode fixture. To reproduce them, open Simulation lab in a local analyst-mode console, start a fresh run with seed `2027`, keep the live stream paused and inject the camera surge twice. In Alerts, open either row and select Stored telemetry. Follow the incident link to its Evidence tab to find both source alerts.

- [Alerts queue with two observations linked to one incident](phase-1b-alerts/alert-queue.png)
- [Alert drawer with its original stored observation](phase-1b-alerts/alert-source.png)
- [Incident Evidence tab with independent alert links](phase-1b-alerts/case-alerts.png)

## Milestone 2 · Historical investigation

Alerts, Incidents, Log Explorer and Audit History default to the current run. The investigation run selector lists retained runs with their original seeds. Archived runs carry a read-only label, and record links carry their run ID. An authenticated analyst can refresh an archived alert or case URL and reopen the same evidence.

`GET /api/runs` lists the retained runs. The four record queries, alert detail and incident evidence accept an explicit `run` parameter and use the existing session permissions. Search and filters apply inside SQLite before the page limit. Alerts, telemetry and audit use their increasing persisted IDs as cursors. Incidents use creation order in either direction, so a later priority or status update does not change a case's position. Archive reads reuse the existing records and run indexes.

An archived incident shows its stored notes, response results and source alerts. Editing and response controls appear in the live case workflow. The command handlers still check case and response IDs against the current run. Source evidence links resolve within their original run. Simulated event time, telemetry receipt time and recorded action time retain their distinct labels and timestamps. Missing timestamps display as `Unavailable`.

The analyst browser fixture creates two runs, stores 27 alerts in the first, and finds the last alert through both pagination and search after archiving the run. It reloads that alert and its linked case, verifies the persisted note, and tests an attempted edit. The backend fixture also checks all four searchable lists, mismatched run IDs, anonymous reads and archived replay rejection.

All 58 backend tests, the frontend type check and static build, and the plain, protected and analyst Chrome suites passed.

## Milestone 3 · Crucible runs across restarts

Crucible stores each attempt in `arena_jobs` in the configured V2 SQLite database. A record includes the run ID, suite, seed, case count, scenario families, frozen scenario inputs, latest progress, timestamps and finished results. The existing local worker runs one evaluation at a time. The console lists recent attempts under **Saved run** and links directly to each attempt by ID.

A completed run opens with its original ID, findings and saved scenario inputs. JSON and CSV exports read the recorded result. A scenario replay creates an attempt from the saved scenario and retains its source reference. Durable history starts with runs created by this version.

Startup marks previously queued or running attempts **Interrupted**, with their last recorded progress. Retrying uses the frozen inputs, begins at zero and creates a new ID linked to the original attempt. The interrupted record preserves its own progress and status.

Two local restart tests use independent API processes and one isolated SQLite database per test. The completed run retained its ID, settings, progress and full result, produced byte-identical JSON and CSV with a fresh report directory, and replayed the exact scenario and digest. The interrupted run retained its one-of-two checkpoint, and a queued run retained zero progress. The retry used the exact saved inputs, completed both cases under a new ID and preserved the original Interrupted record.

A separate Chrome check opened the completed run after a process restart, downloaded both formats, and retried the interrupted run through the console. All 60 backend tests, the frontend type check and static build, and the plain, protected and analyst Chrome suites passed.

The first unclosed gate in the [development roadmap](DEVELOPMENT_ROADMAP.md) is P0, **Freeze a repeatable comparison**. The [isolation report](ISOLATION_REPORT.md) records two clean rehearsals. The gate calls for three reproductions and cold and warm startup timings. The next Phase 1B engineering item is durable case and response evidence to support the roadmap's approval-gated bounded investigation loop.

## Milestone 4 · Archived Horizon evidence

When an analyst approves a reviewed Horizon plan, the transaction keeps the exact preview, its ID and revision, the reviewer and decision time, the reviewed case versions and source samples, and the response group. The group retains the resulting verification and automatic or analyst-initiated rollback evidence. An archived case can open its exact record from the approval in the Timeline or from its Response tab. The run-scoped evidence read uses the existing console authentication. Older entries keep their recorded outcomes, with missing preview evidence shown as unavailable.

The archive regression approves and rolls back a seeded response, starts a new simulation run, reopens the original SQLite database, and compares the archived preview, verification and rollback against the original responses. The Crucible completion and interruption restart tests also passed again on this branch.

## Read-only Agentic Investigation

The roadmap has no Phase 1C section. This is the gateway slice of its P1 bounded investigation loop. From an assigned current gateway case, the investigator reads the flagged source window, checks the modeled redundant backbone path and inspects the latest stored observation for the other gateway. It only uses observations within 60 simulated seconds and checks that the evidence and response context still match before publishing the preview.

With seed `2027`, inject `gateway` `integrity`, claim the case and record a `standby` `normal` observation. The investigator requests a single-case Horizon preview. In a separate run, record `standby` `integrity`. The linked backup alert triggers a scope revision and a joint Horizon preview for both cases. The Timeline links the revision to the exact saved alert and sample. An unavailable backup observation produces an evidence request. The investigator records evidence and requests forecasts. The existing Horizon owner, classification and plan approval checks govern any response action.

The seeded clear and flagged paths both requested their expected scopes. Horizon returned human review in both fixtures under the existing safety constraints. The regression checked that investigation created zero leases or approvable plans and that retrying the same request added no duplicate timeline entries. All 64 backend tests, the static build, frontend type check and three Chrome suites passed. The analyst suite followed the archived approval link and confirmed both gateway branches, including the exact backup alert link on the revision event.
