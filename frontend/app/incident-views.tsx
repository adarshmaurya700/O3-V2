import { useState } from "react";
import {
  Activity,
  ArrowUpRight,
  Check,
  ChevronRight,
  CircleAlert,
  Clock3,
  FileText,
  Fingerprint,
  Layers3,
  ListChecks,
  Network,
  Search,
  Shield,
  ShieldCheck,
} from "lucide-react";
import {
  AnalystActor,
  CommandResult,
  EventRow,
  Incident,
  Snap,
  classificationLabels,
  pct,
  title,
  utcTimestamp,
} from "./types";

const signals: Record<string, string> = {
  volume: "Abnormal traffic volume",
  peers: "Unexpected peer traffic",
  retries: "Repeated connection failures",
  integrity: "Heartbeat integrity fault",
  behaviour: "Unusual device behaviour",
};
export const signalName = (i: Incident) => signals[i.kind] ?? title(i.kind);
const evidenceLabels: Record<string, string> = {
  volume_ratio: "Traffic volume ratio",
  packet_size_ratio: "Packet size ratio",
  receive_ratio: "Received-to-sent traffic ratio",
  connections: "Connections",
  destinations: "Distinct destinations",
  failures: "Connection failures",
  latency_ms: "Latency (ms)",
  heartbeat_errors: "Heartbeat errors",
  availability: "Device availability",
  protocol_changed: "Change from expected protocol",
};
export const evidenceLabel = (feature: string) => evidenceLabels[feature] ?? title(feature);
export function Badge({ value }: { value: string }) {
  return <span className={"badge " + value.toLowerCase()}>{title(value)}</span>;
}
function time(iso: string) {
  return iso.slice(11, 19);
}

export function RecentIncidents({
  snap,
  open,
  showAll,
}: {
  snap: Snap;
  open: (id: string) => void;
  showAll: () => void;
}) {
  const recent = [...snap.incidents]
    .sort((a, b) => b.last_sample - a.last_sample)
    .slice(0, 4);
  return (
    <section className="panel recent">
      <div className="panelhead">
        <h2>
          <FileText />
          Recent incidents
        </h2>
        <button className="link" onClick={showAll}>
          View all <ArrowUpRight size={15} />
        </button>
      </div>
      {recent.length ? (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Incident ID</th>
                <th>Incident</th>
                <th>Priority</th>
                <th>State</th>
                <th>Last seen · UTC</th>
                <th>
                  <span className="sr-only">Investigation</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {recent.map((r) => (
                <tr key={r.id}>
                  <td>
                    <button className="idlink" onClick={() => open(r.id)}>
                      {r.id}
                    </button>
                  </td>
                  <td>
                    {signalName(r)}
                    <small>
                      {snap.devices.find((d) => d.id === r.device)?.name ??
                        r.device}
                    </small>
                  </td>
                  <td>
                    <Badge value={r.priority.level} />
                  </td>
                  <td>
                    <Badge value={r.state} />
                  </td>
                  <td className="num">{time(r.latest.time)}</td>
                  <td>
                    <button
                      className="iconbtn"
                      aria-label={"Investigate " + r.id}
                      onClick={() => open(r.id)}
                    >
                      <ChevronRight size={16} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="empty">
          Detected incidents will appear here as the simulation runs.
        </p>
      )}
    </section>
  );
}

export function Timeline({ events, analystMode = false }: { events: EventRow[]; analystMode?: boolean }) {
  if (!events.length)
    return <p className="empty">No audit events to display.</p>;
  return (
    <ol className="timeline">
      {events.map((e) => {
        const actor = e.details.actor;
        const note = e.details.note ?? e.details.reason;
        return (
          <li key={e.seq}>
            <div>
              <strong>{title(e.event)}</strong>
              {analystMode && (
                <small>
                  Recorded action time{" "}
                  <time dateTime={e.occurred_at ?? undefined}>{utcTimestamp(e.occurred_at)}</time>
                  {typeof actor === "string" && actor && <> · {actor}</>}
                </small>
              )}
              <small>
                Window {e.tick} · Event {e.seq}
              </small>
            </div>
            {analystMode && typeof note === "string" && note && <p className="case-history-note">{note}</p>}
            {Object.keys(e.details).length > 0 && (
              <details>
                <summary>Evidence</summary>
                <pre>{JSON.stringify(e.details, null, 2)}</pre>
              </details>
            )}
          </li>
        );
      })}
    </ol>
  );
}

function IncidentHeading({
  incident: i,
  snap,
}: {
  incident: Incident;
  snap: Snap;
}) {
  return (
    <div className="casehead">
      <div className={"caseicon " + i.priority.level.toLowerCase()}>
        <Shield size={24} />
      </div>
      <div>
        <div className="record-id">{i.id}</div>
        <h2>{signalName(i)}</h2>
        <div className="casemeta">
          <span>
            <Network />
            {snap.devices.find((d) => d.id === i.device)?.name ?? i.device}
          </span>
          <span>
            <Clock3 />
            {time(i.latest.time)} UTC
          </span>
        </div>
      </div>
      <Badge value={i.priority.level} />
    </div>
  );
}

export function IncidentQueue({
  snap,
  selected,
  analystMode = false,
  actor = null,
  choose,
  open,
  compare,
}: {
  snap: Snap;
  selected?: Incident;
  analystMode?: boolean;
  actor?: AnalystActor | null;
  choose: (id: string) => void;
  open: (id: string) => void;
  compare: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [level, setLevel] = useState("All priorities");
  const [state, setState] = useState("All states");
  const [owner, setOwner] = useState("all");
  const caseState = (row: Incident) => analystMode ? row.case?.status ?? row.state : row.state;
  const filtered = snap.incidents.filter(
    (r) =>
      (level === "All priorities" || r.priority.level === level) &&
      (state === "All states" || state === caseState(r)) &&
      (owner === "all" ||
        (owner === "mine" && actor !== null && r.case?.assignee === actor.username) ||
        (owner === "unassigned" && !r.case?.assignee)) &&
      [
        r.id,
        r.kind,
        r.device,
        signalName(r),
        analystMode ? r.case?.assignee : undefined,
        snap.devices.find((d) => d.id === r.device)?.name,
      ]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const i = filtered.find((r) => r.id === selected?.id) ?? filtered[0];
  return (
    <div className="casegrid">
      <section className="panel queue-panel">
        <div className="panelhead">
          <h2>
            <Shield />
            Incident queue
          </h2>
          <span className="count">{filtered.length}</span>
        </div>
        <div className="queuefilters">
          <label className="searchbox">
            <Search />
            <input
              aria-label="Search incidents"
              placeholder="Search incidents or devices"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <div className="filterpair">
            <label>
              Priority
              <select value={level} onChange={(e) => setLevel(e.target.value)}>
                {[
                  "All priorities",
                  "Critical",
                  "High",
                  "Medium",
                  "Low",
                  "Informational",
                ].map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
            <label>
              State
              <select value={state} onChange={(e) => setState(e.target.value)}>
                {[
                  "All states",
                  ...new Set(snap.incidents.map(caseState)),
                ].map((v) => (
                  <option key={v} value={v}>
                    {title(v)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {analystMode && (
            <label>
              Assigned to
              <select value={owner} onChange={(event) => setOwner(event.target.value)}>
                <option value="all">All owners</option>
                <option value="mine" disabled={!actor}>Assigned to me</option>
                <option value="unassigned">Unassigned</option>
              </select>
            </label>
          )}
        </div>
        {filtered.length ? (
          <div className="queue-scroll">
            <table className="queue-cards" aria-label="Matching incidents">
              <tbody>
                {filtered.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <button
                        className={
                          "queue-case" + (r.id === i?.id ? " current" : "")
                        }
                        aria-pressed={r.id === i?.id}
                        onClick={() => choose(r.id)}
                      >
                        <span className="queue-case-top">
                          <span className="record-id">{r.id}</span>
                          <Badge value={r.priority.level} />
                        </span>
                        <strong>{signalName(r)}</strong>
                        <span className="queue-case-meta">
                          {r.device} <span>{analystMode ? r.case?.assignee ?? "Unassigned" : time(r.latest.time)}</span>
                        </span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="empty">No incidents match these filters.</p>
        )}
      </section>
      {i ? (
        <section className="panel casepreview">
          <IncidentHeading incident={i} snap={snap} />
          <div className="casefacts">
            <div>
              <small>Current state</small>
              <Badge value={caseState(i)} />
            </div>
            <div>
              <small>Priority score</small>
              <strong>{i.priority.score} / 100</strong>
            </div>
            <div>
              <small>Observations</small>
              <strong>{i.count}</strong>
            </div>
          </div>
          {analystMode && i.case && (
            <p>{i.case.assignee ?? "Unassigned"} · {classificationLabels[i.case.classification]}</p>
          )}
          <div className="caseblocks">
            <section>
              <h3>
                <Fingerprint />
                Detection evidence
              </h3>
              <dl className="rowfacts">
                {i.detection.evidence.map((e) => (
                  <div key={e.feature}>
                    <dt>{analystMode ? evidenceLabel(e.feature) : title(e.feature)}</dt>
                    <dd>
                      {e.value} <small>Median {e.baseline}</small>
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
            <section>
              <h3>
                <Layers3 />
                Dependent services
              </h3>
              <div className="chips">
                {i.priority.downstream.map((s) => (
                  <span key={s}>{title(s)}</span>
                ))}
              </div>
            </section>
          </div>
          <div className="decisionstrip">
            <ShieldCheck />
            <div>
              <small>{i.selected ? "Selected response" : "Decision"}</small>
              <strong>{i.selected ? title(i.selected) : analystMode ? "Awaiting analyst decision" : "Human review"}</strong>
            </div>
          </div>
          <div className="actions">
            <button className="primary" onClick={() => open(i.id)}>
              Open investigation
            </button>
            <button onClick={() => compare(i.id)}>Compare responses</button>
          </div>
        </section>
      ) : (
        <section className="panel">
          <p className="empty">
            Select a matching incident to inspect its evidence.
          </p>
        </section>
      )}
    </div>
  );
}

type PlanView = {
  plan_id?: string | null;
  model_version: string;
  forecast_method: string;
  selected: {
    actions: Record<string, string>;
    predicted: Record<string, {
      services: Record<string, { predicted: number; lower_90: number; upper_90: number; service_floor: number }>;
      residual_risk: { predicted: number; lower_90: number; upper_90: number; budget: number };
    }>;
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
}: {
  i: Incident;
  snap: Snap;
  analystMode: boolean;
  actor: AnalystActor | null;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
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
  const forecast = plan?.selected?.predicted;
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
          {analystMode ? "Response approval" : "Foresight · joint service forecast"}
        </h2>
        <span className="subtle">15 / 30 / 60 seconds</span>
      </div>
      <p>{analystMode
        ? "Preview reversible actions for up to three devices and check which services could be affected. O₃ applies a control only after approval and checks the outcome in the simulation."
        : "Compare a bounded set of reversible actions for this incident and up to two other active incidents. The service model is advisory; independent temporal verification still gates application."}</p>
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
                (analystMode && included.some((incident) => incident.device === row.device))))}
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
            Apply verified plan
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
          {plan.selected ? (
            <>
              <div className="foresight-actions">
                {Object.entries(plan.selected.actions).map(([id, action]) => (
                  <span key={id}>{id} <strong>{title(action)}</strong></span>
                ))}
              </div>
              <div className="foresight-horizons">
                {["15", "30", "60"].map((horizon) => {
                  const value = forecast?.[horizon];
                  if (!value) return null;
                  const risk = value.residual_risk;
                  return (
                    <article key={horizon}>
                      <h3>{horizon} seconds</h3>
                      <p>{analystMode ? "Estimated remaining risk " : "Residual "}{risk.predicted.toFixed(3)} · 90% interval {risk.lower_90.toFixed(3)}–{risk.upper_90.toFixed(3)}</p>
                      <ul>
                        {Object.entries(value.services).map(([name, service]) => (
                          <li key={name}>
                            {title(name)}
                            <strong>{pct(service.predicted)}</strong>
                            <small>range {pct(service.lower_90)}–{pct(service.upper_90)} · {analystMode ? "minimum service level" : "floor"} {pct(service.service_floor)}</small>
                          </li>
                        ))}
                      </ul>
                    </article>
                  );
                })}
              </div>
            </>
          ) : (
            <p className="foresight-note">
              {analystMode
                ? "O₃ found no action that met the simulated risk and service requirements."
                : "No candidate met the joint risk, relative service-floor and analyst-review constraints."}
              {plan.rejection_reasons.length > 0 && " " + plan.rejection_reasons.join("; ")}
            </p>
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
      <small className="foresight-note">{analystMode
        ? "Forecast ranges describe model uncertainty. The simulated outcome is verified after execution."
        : "Forecast uncertainty is validation-calibrated; empirical held-out coverage can be below its nominal 90%."}</small>
    </section>
  );
}

export function ResponseEngine({
  i,
  snap,
  events,
  analystMode,
  actor,
  openPlaybook,
  busy,
  command,
}: {
  i: Incident;
  snap: Snap;
  events: EventRow[];
  analystMode: boolean;
  actor: AnalystActor | null;
  openPlaybook: () => void;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
}) {
  const probe =
    i.recovery_verification ?? i.rollback_verification ?? i.verification;
  const chosen = i.candidates.find((r) => r.action === i.selected);
  return (
    <div className="responsegrid">
      <div>
        <ForesightPanel key={i.id} i={i} snap={snap} busy={busy} command={command} analystMode={analystMode} actor={actor} />
        <section className="panel">
          <IncidentHeading incident={i} snap={snap} />
          <div className="casefacts">
            <div>
              <small>State</small>
              <Badge value={analystMode ? i.case?.status ?? i.state : i.state} />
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
            <span className="subtle">{analystMode ? "Risk limit" : "Risk budget"} ≤ 0.85</span>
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
                  <th>{analystMode ? "Remaining risk" : "Residual"}</th>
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
                  {["human_review", "verification_failed"].includes(e.event) ? (
                    <CircleAlert />
                  ) : (
                    <Check />
                  )}
                  {title(e.event)}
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
                  <dd>{probe.violations.length}</dd>
                </div>
              </dl>
            </>
          ) : (
            <p className="empty">No executed action to verify.</p>
          )}
        </section>
      </div>
    </div>
  );
}
