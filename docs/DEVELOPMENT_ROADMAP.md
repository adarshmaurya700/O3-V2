# O3 V2 development roadmap

GENISYS 2027 · Problem Statement 06, Sentinel · Round 1

Phase 0 establishes the local baseline. The milestones below are proposed work for a later phase. Each gate is a proposed acceptance target. Measurements from Phase 0 belong in [the technical audit](O3_V2_AUDIT.md) and [the isolation report](ISOLATION_REPORT.md).

## Round 1 demonstration

An analyst receives a flagged synthetic observation, inspects the evidence, claims the case and records a classification. A local agent checks related observations and dependent services, compares permitted simulated responses, then explains its recommendation or requests more evidence. An authorized case owner reviews a specific plan. The demonstration ends with the recorded decision, probe results and the ability to inspect or reverse the resulting simulated control. A second case exercises the human-review path when service guarantees cannot be met.

Use the existing console, synthetic campus, local API and V2 SQLite file. Foresight supplies the predictive response work requested as Horizon. Arena supplies the synthetic testing work requested as Crucible. Use these names together in the presentation so judges can follow the source and the live console.

## Proposed architecture

Keep one local API process and the existing frontend. The first increment needs a small coordinator at the application service boundary. It can reuse the existing simulator, model, planner, case store and transaction semantics.

1. **Observe.** Capture the run, case version, sample IDs, actual feature deviations, detector version and dependent services. Reuse `telemetry.features`, `detection.Detector.inspect`, `campus.downstream` and `operations.Store.timeline`. Store input references alongside the decision so a reviewer can reconstruct it.
2. **Investigate and decide.** Give the coordinator typed local operations for reading case history, reading the service graph and previewing Foresight candidates. Let it choose the next operation from missing evidence or a failed plan precondition. Use an explicit per-case step and elapsed-time budget. When an observation is stale, the budget is exhausted, or every candidate fails, record the unresolved question and return it to the owner. Replay the same evidence against the same policy version.
3. **Review and apply.** Present the candidate, rejected alternatives, risk budget, service floors and uncertainty. Reuse `analyst_cases.require_owner`, `Store.foresight_plan`, `Store.apply_joint` and the existing revision-bound plan ID. The coordinator can request review. An authenticated human records approval or rejection through the existing case command. Preserve the existing distinct-device and three-incident bounds.
4. **Verify and recover.** Compare predicted service and residual risk with independently seeded simulated readback in `foresight.verify_joint`. Link the readback and lease owner to the case history. On failure, use the existing rollback mechanism, check the restored state and hand unresolved cases back to the owner. Persist step outcomes before resuming an interrupted investigation.

Keep synthetic scenarios and evaluation labels outside the runtime decision inputs. A structured evidence record should carry model and policy versions, sample references, actor, plan revision, action, outcome and timestamps. Limit future model-generated prose to an explanation of that record. The local typed operations and approval transaction own all state changes.

## Implementation order and acceptance gates

### P0 — Freeze a repeatable comparison

Start with `telemetry.dataset`, `arena.generate_scenarios`, `final_evaluation.detector_report` and the existing test suites. Fix a small presentation seed set before tuning. Include benign maintenance or backup, a confirmed anomaly, and a case with degraded service capacity. Record the commit, dependency lock versions, chosen workflow mode, scenario IDs, seed and manifest digest. Separate the saved presentation seed set from independent evaluation seeds.

**Gate.** Three clean V2 databases reproduce the same input manifest and case decisions. Compare semantic outcomes while allowing generated UUIDs, wall-clock timestamps and process timings to differ. Log cold and warm startup times on the presentation laptop. Capture the test count and any skips. An operator using only the local instructions can complete both demo paths.

### P1 — Add a bounded investigation loop

Build on `operations.Store` and the analyst-mode case path in `console_api.py`. Add persistent investigation steps with evidence references and explicit terminal states for proposed plan, insufficient evidence and human review. Keep existing legacy lab behavior available for baseline comparisons. Exercise the approval-gated analyst surface throughout the judged workflow.

**Gate.** Exercise a case with sufficient evidence, one needing an extra observation, and one requiring abstention. The trace explains the different next step in each case. Every proposal cites persisted evidence and every control change identifies an approved current plan. Retrying the same request creates one effect. A stale preview, rejected proposal, wrong owner or exhausted budget creates zero new leases. Restart between steps and verify that the same action is applied at most once.

### P1 — Verify SOC collaboration and recovery end to end

Extend `test_analyst_identity.py`, `test_analyst_workflow.py` and `frontend/tests/console.cjs` around the two local roles. Cover simultaneous claim, note, classification, escalation, rejection, approval, verification failure, rollback and resolution. Reuse the incident history for the demo evidence, including ownership and case-version changes.

**Gate.** Two concurrent claim attempts produce one owner. A stale owner cannot approve a later revision. A lead can trace the handoff and decision reason. On a forced verification failure, the pre-action control state is restored with unrelated leases intact, or a documented conflict reaches human review. Confirm the outcome after reopening the database. Every exercised state transition has an attributed audit event or an explicitly identified system actor.

### P2 — Measure detection and forecast tradeoffs

Compare the deployed hybrid, supervised forest and study-only temporal forest in `detection.py`, `arena.py` and `final_evaluation.py`. Use causal per-device history across episode boundaries, report known and unseen profiles separately, and retain validation-selected thresholds. Track precision, recall, false alerts per 1,000 benign windows, episode detection latency including missed episodes, and the benign-backup and low-intensity slices. Report sample counts for each metric.

For Foresight, compare the fitted regressor with persistence, temporal-heuristic and deterministic baselines using `foresight.fit_and_evaluate`. Report service RMSE, risk MAE, breach recall, empirical interval coverage **and interval width** by horizon. Distinguish pooled service coverage from simultaneous coverage across all services and horizons. These metrics describe the synthetic generator and twin.

**Gate.** Choose promotion criteria on validation data before opening the final holdout. For the detector, target at least 20% fewer false alerts per 1,000 benign windows than the reproduced hybrid, with at most a two-percentage-point drop in incident recall on either profile group. For the forecast, target lower service RMSE than persistence on independent stress seeds and disclose the coverage–width tradeoff. Retain the baseline when a candidate misses a declared gate. Show absolute counts and seed-to-seed variation.

### P2 — Assemble Round 1 evidence

Use Arena's saved scenario manifests and comparisons to show where the coordinator helps and where the reviewer intervenes. Record end-to-end time from sample to an evidence-backed recommendation, time awaiting human review, verifier disagreement, successful restorations per attempted rollback, and unresolved conflicts. Separate model warmup from interactive decision time. Run the same cases under the existing analyst workflow for comparison. A timing claim about people requires observed, consented operator sessions.

**Gate.** Rehearse a short local demonstration with the same seeds. Include a successful decision, an abstention or failed verification, a replay digest and one measured limitation. A judge can follow a sample through its case, evidence, decision and final service state. All claims on presentation slides identify their dataset, denominator, revision and measurement conditions.

## Regression risks to carry into each milestone

- **Simulator labels can inflate performance.** Freeze holdouts before feature or threshold changes and exclude scenario names, generator truth and hidden twin state from case decisions. Compare causal stream features with the historical episode-grouped study.
- **Approval and lab paths differ.** The interactive analyst path gates decisions in `operations.py`. Arena and the legacy lab have independent simulation behavior. Verify the selected mode at startup and prove the judged workflow cannot reach a control change through a legacy shortcut.
- **A valid plan can become stale.** Keep incident versions, observations, conditions and current leases bound to the reviewed plan. Test a concurrent change between preview and approval, duplicate requests and unrelated lease owners during recovery.
- **Forecasts and probes model the same fictional campus.** Fresh verifier seeds help identify simulated disagreement. Record residual risk, floor violations and abstentions for challenging cases. Qualify all measured claims by their synthetic scope.
- **Long evaluations compete with interactive work.** Instrument model warmup, SQLite write-lock duration, work-queue depth and browser latency. Persist job progress before promising restart or resume support. Measure responsiveness while a representative Arena case runs.
- **Isolation can regress through configuration.** Include V2-only database, local-origin, fresh-session and remote-free Git checks when changing launch scripts or configuration. Keep credentials, generated state and evaluation exports out of the repository. Any later hosting decision requires its own authorization and independent project configuration.
