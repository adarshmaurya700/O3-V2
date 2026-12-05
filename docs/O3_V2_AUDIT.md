# O3 V2 technical audit

## Baseline for GENISYS Round 1

O3 can demonstrate a complete defensive decision on synthetic telemetry. An observation becomes a scored incident, an analyst can classify and hand off the case, and a proposed control can be approved, verified and rolled back inside a campus simulation. The strongest demonstration is an incident timeline that shows the evidence, the operator decision and the measured simulation outcome.

The V1 checkout on the release branch is at `c60d1c36036f8fd500e421c2cda452289ca548be`. V2 takes its source from the local analyst workflow commit `0f86d078293e023b8ecc239047f3bbdb849091aa`, its direct child. The child adds the named analyst and lead workflow and preserves the original simulation path. The local branch history establishes provenance. It does not establish which commit a hosting provider currently serves. The isolation report records the actual environment, build, tests and runtime checks from Phase 0. Historical study figures below are labeled separately. [Isolation and verification](ISOLATION_REPORT.md)

## 1. Frontend architecture and routes

The Next.js App Router exposes one console page. Its client-side navigation uses `/#overview`, `/#incidents`, `/#investigation`, `/#network-topology`, `/#response-safety`, `/#playbooks`, `/#ml-analytics` and `/#simulation-lab`. The selected incident lives in React state. Sharing the investigation hash alone loses the incident selection on reload.

The page reads catalogs, session state and benchmark data through same-origin REST calls. An EventSource supplies snapshots. Investigation fetches the selected incident timeline separately. The graph uses React Flow and charts use Recharts. Development uses a local API rewrite. The build exports static assets that FastAPI can serve alongside the API. The relevant modules in `frontend/app/` are `page.tsx`, `types.ts`, `incident-views.tsx`, `case-workflow.tsx`, `analytics.tsx`, `topology.tsx` and `lab-views.tsx`. `frontend/next.config.mjs` controls routing for development and export.

## 2. Backend APIs and services

`api.py` creates the FastAPI application and mounts the static console when its export exists. `/healthz` checks a SQLite connection. Legacy unprefixed routes use an in-memory `GraphLab` with a smaller device catalog. Its records disappear on restart. Legacy incident mutations are disabled in analyst mode.

`console_api.py` provides the campus API under `/api`. Read routes cover the session, snapshot, device catalog, paginated telemetry and audit records, ranked incidents, alert summaries, candidates, verification, topology and playbooks. Commands cover synthetic injection, replay, condition changes, reset, simulation controls, case changes, remediation, recovery and rollback. Foresight and Arena have their own route groups. Store commands use a UUID idempotency header and validate request bodies. Each app process starts a clock that checks for a running simulation once per second. Each SSE connection independently polls the store for snapshots.

## 3. Database schema and persistence

`operations.py` defines nine SQLite tables. `runs` records seed, tick and conditions. `samples` stores windows, receipt times and replay ancestry. `incidents` combines indexed identity/state columns with a JSON case record. `leases` records the policy owned by each incident. `audit` orders transitions by sequence. `requests` persists command payloads and results for retry handling. `response_groups` and `response_group_members` track joint controls. `case_plans` binds a preview to a run, actor and incident set.

`Store.transaction` uses a fresh connection per transaction and `BEGIN IMMEDIATE` for writers. The same request key and payload can return the earlier result. A conflicting payload is rejected. Reset opens a new run while retaining earlier history. Initialization adds missing timestamp and replay columns to earlier schemas. Referential integrity, migration versioning and retention rely primarily on application code. The legacy API and Arena job index have separate lifetimes from the campus store.

## 4. Device simulation and telemetry ingestion

`telemetry.py` defines nine enrolled campus devices, four benign conditions, five known anomalous families and two held-out families. Three additional profiles support evaluation. `observe` uses a seed, device and tick to generate a five-second window. The synthetic clock has a fixed epoch. SQLite records the actual receipt time separately.

`Store.advance` rotates through devices on the scheduler and introduces a scheduled anomalous observation every 41 ticks. `Store.ingest` scores and persists each window. `POST /api/inject` accepts an enrolled device and scenario, and replay references a stored sample. Protocol names such as MQTT and CoAP identify simulated behavior. Device enrollment, authenticated collectors, message brokers and a public raw-telemetry intake are absent.

## 5. ML detection and alert classification

`detection.Detector` trains a supervised random forest and global and per-device Isolation Forests on locally generated observations. The live detector combines the forest's positive-class vote, a bounded rules score and a per-device anomaly score. The classifier trains on 3,600 synthetic windows and selects its threshold on 1,800 validation windows. The original held-out test contains 2,700 windows. Labels stay outside the ten input features. Each detection exposes its scores and the three largest normalized deviations from its benign baseline.

`campus.signature` assigns the strongest signal family, including volume, peers, retries and integrity. `campus.priority` combines evidence and operational importance. These explainable rules and the analyst's threat/benign/false-positive decision are distinct from the model flag. `/api/alerts` projects incident records. There is no independent alert lifecycle. No field data establishes accuracy on an actual IoT network. Historical precision and recall should retain the family, device and split on which they were measured.

## 6. Incident management and analyst collaboration

`Store.ingest` groups repeated observations by run, device and signature while a matching incident is contained or under review. Analyst mode also checks that the case is unresolved. The queue ranks incidents and supports owner, state and priority filtering. A case has its own status, classification, assignee and version alongside the operational response state.

`analyst_cases.update_case`, `frontend/app/case-workflow.tsx` and the case API implement claim, classification, attributed notes, escalation from analyst to lead, and resolution. Ownership and a case version protect simultaneous edits. Closing requires a classification, decision note and release of any active control. This supports a two-person handoff. The code supplies one analyst and one lead from configuration. Arbitrary teams, queues, notifications, attachments and SLA tracking are missing.

## 7. Horizon predictive response

The existing product calls this engine **Foresight**. `foresight.py` and `temporal.py` forecast eight service-health values and residual risk at 15, 30 and 60 simulated seconds. Validation chooses a forecast method using service RMSE. The training and evaluation code includes a random forest and deterministic, persistence and temporal baselines. Held-out residuals calibrate service intervals.

`evaluate_joint` enumerates the five allowed controls across one to three distinct incident devices, up to 125 combinations. It evaluates residual risk, downstream service floors, uncertainty and disruption. A plan can legitimately return no feasible candidate. `verify_joint` uses fresh simulation draws but shares the underlying twin with preflight. V1's archived `FINAL_TECHNICAL_REPORT.md` at commit `0f86d07` recorded 88.76% coverage of individual service values for the revised intervals on an independent synthetic stress set. Only 61.11% of trajectories stayed inside every interval across all services and horizons. These historical estimates depend on the twin and the evaluation unit.

## 8. Response execution, verification and rollback

`campus.py` defines service dependencies and the allowlisted monitor, restrict, rate-limit, partial and isolate actions. `Store.ingest` can apply a feasible action automatically in simulation mode. In analyst mode it opens the incident for review. Approval checks the actor's ownership, threat classification, decision reason and versioned plan context. `Store.apply_joint` changes leases together. `Store.validate_containment` and `verify_joint` compare observed simulation results with a baseline and can escalate after a failed check. `Store.rollback_joint` checks restoration of prior leases while retaining unrelated controls.

Recovery requires operator-attested synthetic remediation and three consecutive, strictly increasing clean observations after remediation, spanning at least ten simulated seconds. `Store.recovery_blocker` rejects replayed evidence and checks overlapping downstream dependencies. `Store.finish` verifies after releasing the lease and restores it if the readback fails. A lease changes SQLite and the simulator's policy model. There is no firewall, switch, endpoint or credential-management connector.

## 9. Crucible testing capabilities

The existing product calls this harness **Arena**. `arena.FAMILY_CATALOG` defines 22 synthetic families. Quick and comprehensive suites default to 12 and 120 scenarios, with a maximum of 1,000 per request. `run_suite` isolates case state in temporary SQLite files, compares response methods, records seeds, hashes completed scenario manifests and distinguishes runner exceptions from modeled policy failures. The UI and API support job start, progress, cancellation, replay and JSON/CSV export. Independent evaluation code lives in `final_evaluation.py`. The temporal classifier in `arena.fit_temporal_detector` is a research comparator.

One worker executes scenarios per process. The coordinator keeps its registry, cancellation events and results in memory. Completed reports can survive on disk while the API loses lookup and replay by job ID after restart. Cancellation is cooperative. Digest equality covers scenario inputs and does not establish equality of timing or runtime environment.

## 10. Authentication, permissions and audit

`deployment_access.DemoAccess` supports initial Basic authentication, expiring HMAC-signed HttpOnly cookies and origin checks for mutations. Evaluator mode has a shared identity and optional review-link exchange. Analyst mode uses separately configured analyst and lead identities, actor-bound signing and independent credentials. It disables the shared evaluator review exchange. The server supplies the actor in request state. `analyst_identity.py`, `analyst_cases.py` and `operations.py` enforce case ownership and role-specific privileges, including lead-only reset and condition changes. Local simulation mode can run without sign-in.

`Store.log` records event sequence, run, incident, simulation tick and event details. Analyst-mode events receive a UTC occurrence time. Operator decisions include the authenticated actor, role and reason where applicable. Older rows retain unknown timestamps. Audit records are ordinary SQLite rows. The implementation lacks tamper evidence, centralized identity provisioning, per-session revocation and an independently protected audit sink.

## 11. Existing AI and agentic behavior

The demonstrable loop is observe → detect → prioritize → compare actions → apply or request review → probe → retain or roll back. Machine learning materially contributes to anomaly scoring and forecasting. Explicit safety checks constrain a small action space and can override the initial selection. The evidence consists of actual scores, candidates, a recorded decision and observed simulation readback. The implementation has no LLM, external agent provider, free-form tool planner or online policy learning. A scripted scenario can exercise genuine conditional decisions because evidence, workload and active leases can change the outcome.

## 12. Fixed assumptions and incomplete functions

- `campus.SERVICES`, `ESTIMATES` and `PLAYBOOKS` encode a fixed campus graph, policy effect assumptions and catalog. `temporal.py` adds synthetic dynamics. Deployment-specific topology discovery and independent field calibration are missing.
- `console_api.results` serves a stored benchmark JSON for Analytics. Running the live simulator does not refresh that study. Live Arena summaries are a separate source. The UI's benchmark values must be identified as historical when presenting them.
- `triage/study.py` includes fixed case packets and supports collecting manual and assisted trial results. A rehearsal or the presence of the study harness cannot substantiate a time-saving claim about human analysts.
- Device-to-incident grouping handles repetition on one device. Joint planning lets an operator select cases on distinct devices. Cross-device causal incident correlation and learned escalation policies are absent.

## 13. Security, reliability and regression risks

- **Keep both response modes under test.** The automatic workflow and approval-gated workflow intentionally make different decisions at ingestion. A regression that applies a lease before review would invalidate the analyst demonstration. Cover stale previews, authorization, rejected plans and unrelated-lease preservation.
- **Protect audit meaning.** Separate event time, receipt time and operator action time in any new evidence export. Preserve historical nulls and simulation provenance. State-changing routes should retain idempotency and actor attribution. Arena jobs currently lack the campus command ledger.
- **Bound resource use.** Each Arena submission starts a daemon thread that may wait for a single execution lock. Completed results remain in memory. Every SSE connection reads a snapshot once per second, including all current incidents. SQLite serializes writers and each API process starts its own simulation clock. The architecture suits a single-process local demo. Scaling requires explicit scheduler ownership, bounded jobs, paginated reads and measured contention.
- **Measure the safety trade-off.** Forecast and verification share model assumptions. Keep evaluation-only families separate, report interval coverage and width together, and count referrals and rollbacks alongside successful containment. Preserve raw seeded evidence and identify the exact revision and configuration for presentation claims.

## Verification evidence and next work

The inherited suites cover legacy behavior (`test_o3.py`, `test_graph.py`), campus/response/Arena invariants (`test_campus.py`), forecast calibration (`test_foresight_calibration.py`), access control (`test_deployment_access.py`, `test_analyst_identity.py`) and analyst handoff and stale approvals (`test_analyst_workflow.py`). `browser_check.py` drives the console and analyst Playwright scripts under `frontend/tests/`. Source coverage above describes the implemented paths. Phase 0 commands, pass/fail outcomes and unresolved verification limits are recorded in the [isolation report](ISOLATION_REPORT.md). The [development roadmap](DEVELOPMENT_ROADMAP.md) identifies the priority changes and evidence to collect before expanding the prototype.
