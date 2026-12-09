"use client";

import { useState } from "react";
import { Activity, Check, CircleAlert, Layers3, ListChecks, ShieldCheck } from "lucide-react";
import { Badge, IncidentHeading } from "./incident-views";
import type { ImpactForecast } from "./network-model";
import { AnalystActor, CommandResult, EventRow, HorizonForecast, Incident, Snap, horizonSeconds, pct, title } from "./types";
import "./horizon.css";

function ForecastMatrix({ data }: { data: HorizonForecast }) {
  const services = Object.entries(data["15"].services);
  return (
    <div className="hz-forecast">
      <h3>Predicted service health</h3>
      <p>Each estimate includes a nominal 90% interval. The floor is the minimum configured health. Preflight compares the candidate with the simulated baseline, rejecting new or worsened floor breaches and routing existing breaches on affected services to review.</p>
      <div className="scroll" role="region" aria-label="Service health forecasts and uncertainty" tabIndex={0}>
        <table>
          <thead><tr>
            <th scope="col">Service</th><th scope="col">Service floor</th>
            {horizonSeconds.map((h) => <th key={h} scope="col">{h} simulated seconds</th>)}
          </tr></thead>
          <tbody>
            {services.map(([name, service]) => <tr key={name}>
              <th scope="row">{title(name)}</th>
              <td>{pct(service.service_floor)}</td>
              {horizonSeconds.map((h) => {
                const estimate = data[h].services[name];
                return <td key={h}>
                  <strong>{pct(estimate.predicted)}</strong>
                  <small>{pct(estimate.lower_90)}–{pct(estimate.upper_90)}</small>
                  {estimate.predicted < estimate.service_floor && <small className="hz-attention">Below floor</small>}
                </td>;
              })}
            </tr>)}
            <tr className="hz-risk">
              <th scope="row">Residual risk</th><td>Budget ≤ {data["15"].residual_risk.budget}</td>
              {horizonSeconds.map((h) => {
                const risk = data[h].residual_risk;
                return <td key={h}><strong>{risk.predicted.toFixed(2)}</strong><small>{risk.lower_90.toFixed(2)}–{risk.upper_90.toFixed(2)}</small></td>;
              })}
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

type PlanView = {
  plan_id?: string | null;
  model_version: string;
  forecast_method: string;
  run_id: number;
  tick: number;
  selected: {
    actions: Record<string, string>;
    predicted: HorizonForecast;
    simulated_counterfactual: Record<string, unknown>;
  } | null;
  human_review_required: boolean;
  rejection_reasons: string[];
  evaluated_combinations: number;
  selection_latency_ms: number;
  planning_replicates: number;
};

function ForesightPanel({
  i,
  snap,
  analystMode,
  actor,
  busy,
  command,
  onInspectForecast,
}: {
  i: Incident;
  snap: Snap;
  analystMode: boolean;
  actor: AnalystActor | null;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
  onInspectForecast: (forecast: ImpactForecast) => void;
}) {
  const [ids, setIds] = useState<string[]>([i.id]);
  const [preview, setPreview] = useState<{ plan: PlanView; revision: string } | null>(null);
  const [decisionReason, setDecisionReason] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const isOpen = (row: Incident) => Boolean(row.case && row.case.status !== "resolved");
  const others = snap.incidents.filter((row) =>
    row.id !== i.id && row.device !== i.device &&
    (analystMode ? isOpen(row) : row.lease_active && ["contained", "human_review"].includes(row.state))
  );
  const included = ids.flatMap((id) => {
    const row = snap.incidents.find((incident) => incident.id === id);
    return row ? [row] : [];
  });
  const revision = analystMode ? JSON.stringify({
    run: snap.run.id,
    cases: included.map((row) => [row.id, row.last_sample, row.case?.version]),
    conditions: snap.devices.map((device) => [device.id, device.condition, device.policies]),
    latestCheck: snap.audit.find((event) => event.event === "probe_readback")?.seq,
  }) : "";
  const plan = preview?.revision === revision ? preview.plan : null;
  const mayDecide = Boolean(
    actor &&
    included.length === ids.length &&
    included.every((row) =>
      row.case?.assignee === actor.username &&
      (row.case.status === "investigating" || (row.case.status === "escalated" && actor.role === "lead")),
    ),
  );
  const confirmedThreats = included.every((row) => row.case?.classification === "threat");
  const note = decisionReason.trim();
  async function refresh() {
    setLoading(true);
    setError("");
    try {
      const response = await fetch("/api/foresight/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ incident_ids: ids }),
      });
      const data = (await response.json()) as PlanView & { detail?: unknown };
      if (!response.ok)
        throw Error(
          typeof data.detail === "string"
            ? data.detail
            : "Could not calculate a response forecast (" + response.status + ")",
        );
      setPreview({ plan: data, revision });
    } catch (reason) {
      setError(String(reason));
      setPreview(null);
    } finally {
      setLoading(false);
    }
  }
  async function decide(action: "apply" | "reject") {
    if (!plan?.plan_id || !mayDecide || !note || (action === "apply" && !confirmedThreats)) return;
    const result = await command("foresight/" + action, { incident_ids: ids, plan_id: plan.plan_id, note });
    setPreview(null);
    if (result) setDecisionReason((current) => current.trim() === note ? "" : current);
  }
  const selection = plan?.selected;
  const forecast = selection?.predicted;
  const group = i.joint_group;
  const activeGroup = group ? snap.incidents.filter((row) => row.joint_group === group && row.lease_active) : [];
  const mayRollBackGroup = !analystMode || (actor && (
    actor.role === "lead" || activeGroup.every((row) => row.case?.assignee === actor.username)
  ));
  return (
    <section className="panel foresight-panel">
      <div className="panelhead">
        <h2>
          <Activity />
          Joint response planning
        </h2>
        <span className="subtle">15, 30 and 60 simulated seconds</span>
      </div>
      <p>{analystMode
        ? "Preview reversible actions for up to three devices. The assigned operator must approve a current plan before a control can change."
        : "Compare reversible controls on up to three devices with active leases. The simulation verifies the selected plan after application."}</p>
      <fieldset className="foresight-select">
        <legend>Incidents in this response plan</legend>
        <label>
          <input type="checkbox" checked disabled />
          <span>{i.id} · {i.device} · current incident</span>
        </label>
        {others.map((row) => (
          <label key={row.id}>
            <input
              type="checkbox"
              checked={ids.includes(row.id)}
              disabled={loading || (!ids.includes(row.id) && (ids.length >= 3 ||
                included.some((incident) => incident.device === row.device)))}
              onChange={(event) => {
                setPreview(null);
                setError("");
                setIds((current) =>
                  event.target.checked
                    ? [...current, row.id]
                    : current.filter((id) => id !== row.id),
                );
              }}
            />
            <span>{row.id} · {row.device} · {title(analystMode ? row.case?.status ?? row.state : row.state)}</span>
          </label>
        ))}
        {!others.length && (
          <small>{analystMode
            ? "No other open cases on different devices."
            : "No other distinct-device incidents have active policy leases."}</small>
        )}
      </fieldset>
      <div className="actions">
        <button
          className="primary"
          disabled={!(analystMode ? isOpen(i) : i.lease_active) || loading || busy}
          onClick={() => void refresh()}
        >
          {loading ? "Forecasting…" : analystMode ? "Preview response" : plan ? "Refresh forecast" : "Calculate joint forecast"}
        </button>
        {!analystMode && plan?.selected && (
          <button
            disabled={busy}
            onClick={() => void command("foresight/apply", { incident_ids: ids })}
          >
            Apply simulated plan
          </button>
        )}
        {group && (!analystMode || activeGroup.length > 0) && (
          <button
            disabled={busy || !mayRollBackGroup}
            onClick={() => void command("foresight/groups/" + group + "/rollback")}
          >
            Roll back joint group
          </button>
        )}
      </div>
      {!analystMode && !i.lease_active && (
        <p className="foresight-note">Joint replanning requires an active replaceable response lease.</p>
      )}
      {preview && !plan && (
        <p className="foresight-note">The case or campus state changed. Preview the response again before deciding.</p>
      )}
      {error && <p className="foresight-error" role="alert">{error}</p>}
      {plan && (
        <>
          {analystMode ? (
            <details className="case-plan-method">
              <summary>Forecast calculation details</summary>
              <p>{plan.model_version} · {title(plan.forecast_method)} · {plan.evaluated_combinations} combinations · {plan.selection_latency_ms.toFixed(1)} ms · {plan.planning_replicates} planning replicates</p>
            </details>
          ) : (
            <div className="foresight-summary">
              <span>{plan.model_version} · {title(plan.forecast_method)}</span>
              <span>{plan.evaluated_combinations} combinations · {plan.selection_latency_ms.toFixed(1)} ms</span>
              <span>{plan.planning_replicates} planning replicates</span>
            </div>
          )}
          {selection ? (
            <>
              <h3>Proposed controls</h3>
              <div className="foresight-actions">
                {Object.entries(selection.actions).map(([id, action]) => (
                  <span key={id}>{included.find((row) => row.id === id)?.device ?? id}
                    <strong>{title(included.find((row) => row.id === id && row.lease_active)?.policy ?? "no active lease")} → {title(action)}</strong>
                  </span>
                ))}
              </div>
              {forecast && <>
                <button className="link" type="button" onClick={() => onInspectForecast({
                  id: "preview", source: "preview", runId: plan.run_id, tick: plan.tick,
                  modelVersion: plan.model_version, actions: selection.actions, predicted: forecast,
                })}>View response impact</button>
                <ForecastMatrix data={forecast} />
              </>}
            </>
          ) : (
            <div className="hz-blocked" role="status">
              <h3>No feasible response</h3>
              <p>None of the evaluated plans satisfies the configured constraints. This preview requires analyst review.</p>
              {plan.rejection_reasons.length > 0 && <ul>{plan.rejection_reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>}
            </div>
          )}
          {analystMode && (
            mayDecide && plan.plan_id ? (
              <div className="case-response-decision">
                <label className="case-text-field">
                  Decision reason
                  <textarea
                    rows={3}
                    maxLength={2000}
                    value={decisionReason}
                    onChange={(event) => setDecisionReason(event.target.value)}
                  />
                </label>
                <div className="actions">
                  <button
                    className="primary"
                    disabled={busy || loading || !note || !plan.selected || !confirmedThreats}
                    onClick={() => void decide("apply")}
                  >
                    Approve response
                  </button>
                  <button disabled={busy || loading || !note} onClick={() => void decide("reject")}>
                    Reject response
                  </button>
                </div>
                {!confirmedThreats && <p>Classify each case as a confirmed threat before approval.</p>}
              </div>
            ) : <p className="foresight-note">The selected cases must be assigned to you before a decision can be recorded.</p>
          )}
        </>
      )}
      {i.temporal_verification && (
        <p className={i.temporal_verification.verified ? "foresight-note" : "foresight-error"}>
          Independent verification {i.temporal_verification.verified ? "passed" : "failed"}
          {i.temporal_verification.prediction_disagreement &&
            " · forecast disagreed with observation (service error " +
            i.temporal_verification.prediction_observation_service_error_max.toFixed(3) + ")"}
        </p>
      )}
      {!plan && i.foresight_plan?.predicted && (
        <details className="case-plan-method">
          <summary>Recorded forecast for {title(i.foresight_plan.selected_action)}</summary>
          <ForecastMatrix data={i.foresight_plan.predicted} />
        </details>
      )}
      <small className="foresight-note">{analystMode
        ? "Forecast ranges describe model uncertainty. The simulated outcome is verified after execution."
        : "Forecast uncertainty is calibrated on validation data. Held-out coverage can be below the nominal 90%."}</small>
    </section>
  );
}

export function Horizon({
  i,
  snap,
  events,
  analystMode,
  actor,
  openPlaybook,
  busy,
  command,
  onInspectForecast,
}: {
  i: Incident;
  snap: Snap;
  events: EventRow[];
  analystMode: boolean;
  actor: AnalystActor | null;
  openPlaybook: () => void;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
  onInspectForecast: (forecast: ImpactForecast) => void;
}) {
  const probe =
    i.recovery_verification ?? i.rollback_verification ?? i.verification;
  const chosen = i.candidates.find((r) => r.action === i.selected);
  const monitor = i.candidates.find((r) => r.action === "monitor");
  return (
    <div className="hz-workspace">
      <ForesightPanel key={i.id} i={i} snap={snap} busy={busy} command={command} analystMode={analystMode} actor={actor} onInspectForecast={onInspectForecast} />
      <div className="hz-columns">
      <div>
        <section className="panel">
          <IncidentHeading incident={i} snap={snap} />
          <div className="casefacts">
            <div>
              <small>Response state</small>
              <Badge value={i.state} />
            </div>
            <div>
              <small title="A temporary simulated control is owned by this incident until release or rollback.">Current case control</small>
              <strong>{i.lease_active ? title(i.policy) : "No active lease"}</strong>
            </div>
            <div>
              <small>{analystMode ? "Estimated remaining risk" : "Predicted residual"}</small>
              <strong>{chosen?.residual.toFixed(2) ?? "—"}</strong>
            </div>
            <div>
              <small>Predicted availability</small>
              <strong>{chosen ? pct(chosen.availability) : "—"}</strong>
            </div>
          </div>
        </section>
        <section className="panel">
          <div className="panelhead">
            <h2>
              <Layers3 />
              Candidate responses
            </h2>
            <span className="subtle" title="Maximum residual score permitted by the simulated campus response policy.">Risk budget ≤ 0.85</span>
          </div>
          <div
            className="scroll"
            tabIndex={0}
            role="region"
            aria-label="Candidate response comparison"
          >
            <table>
              <thead>
                <tr>
                  <th>Action</th>
                  <th title="Remaining modeled threat after this action, in simulation score units.">Residual risk</th>
                  <th title="Monitor-only residual minus the candidate residual, in the same simulation score units.">Risk reduction</th>
                  <th>Availability</th>
                  <th>Affected services</th>
                  <th>Policy check</th>
                </tr>
              </thead>
              <tbody>
                {i.candidates.map((c) => {
                  const chosen = c.action === i.selected;
                  const review = c.action === "human_review";
                  const blocked = c.reasons.length > 0 && !review;
                  return (
                    <tr key={c.action} className={chosen ? "chosen" : ""}>
                      <td>{title(c.action)}</td>
                      <td>{c.residual.toFixed(2)}</td>
                      <td>{monitor && !review ? (monitor.residual - c.residual).toFixed(2) : "—"}</td>
                      <td>{pct(c.availability)}</td>
                      <td>{c.affected.map(title).join(", ") || "None"}</td>
                      <td>
                        <span
                          className={
                            "badge " +
                            (chosen
                              ? "contained"
                              : blocked
                                ? "verification_failed"
                                : review
                                  ? "human_review"
                                  : "")
                          }
                        >
                          {chosen
                            ? "Selected"
                            : blocked
                              ? "Rejected"
                              : review
                                ? "Analyst review"
                                : "Eligible"}
                        </span>
                        {c.reasons.length > 0 && (
                          <small>{c.reasons.map(title).join(", ")}</small>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      </div>
      <div>
        <section className="panel">
          <div className="panelhead">
            <h2>
              <ListChecks />
              Response execution
            </h2>
          </div>
          <div className="decisionstrip">
            <ShieldCheck />
            <div>
              <small>Policy decision</small>
              <strong>{i.selected ? title(i.selected) : analystMode ? "Awaiting analyst decision" : "Human review"}</strong>
            </div>
          </div>
          <p>
            {analystMode
              ? "The timeline records approval, execution, and any rollback in the simulation."
              : i.selected
                ? "The initial policy assessment selected this action for the simulated device."
                : "The candidate responses did not satisfy the automatic response policy."}
          </p>
          <ul className="execution-list">
            {events
              .filter((e) =>
                [
                  "response_selected",
                  "response_approved",
                  "response_rejected",
                  "executing",
                  "verifying",
                  "contained",
                  "verification_failed",
                  "rolled_back",
                  "recovered",
                  "human_review",
                ].includes(e.event),
              )
              .map((e) => (
                <li key={e.seq}>
                  {["human_review", "verification_failed", "response_rejected"].includes(e.event) ? (
                    <CircleAlert />
                  ) : (
                    <Check />
                  )}
                  <div>{title(e.event)}<small>{typeof e.details.actor === "string" ? e.details.actor + " · " : ""}Window {e.tick}</small></div>
                </li>
              ))}
          </ul>
          <button onClick={openPlaybook}>View playbook history</button>
        </section>
        <section className="panel">
          <div className="panelhead">
            <h2>
              <Activity />
              {i.recovery_verification
                ? analystMode ? "Recovery check" : "Recovery readback"
                : i.rollback_verification
                  ? analystMode ? "Rollback check" : "Rollback readback"
                  : "Observed outcome"}
            </h2>
          </div>
          {probe ? (
            <>
              <p>
                {probe.delivered_beacons} of 1,000 service beacons delivered
              </p>
              <dl className="rowfacts">
                <div>
                  <dt>{analystMode ? "Remaining risk score" : "Residual units"}</dt>
                  <dd>{probe.residual}</dd>
                </div>
                <div>
                  <dt>Weighted availability</dt>
                  <dd>{pct(probe.availability)}</dd>
                </div>
                <div>
                  <dt>{analystMode ? "Services below minimum level" : "Service floor violations"}</dt>
                  <dd>{probe.violations.length ? probe.violations.map(title).join(", ") : "None observed"}</dd>
                </div>
              </dl>
            </>
          ) : (
            <p className="empty">No executed action to verify.</p>
          )}
        </section>
      </div>
      </div>
    </div>
  );
}
