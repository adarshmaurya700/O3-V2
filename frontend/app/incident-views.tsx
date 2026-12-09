import { useEffect, useRef, useState } from "react";
import {
  ArrowDownWideNarrow,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Clock3,
  FileText,
  Info,
  ListFilter,
  Network,
  Search,
  Shield,
  ShieldAlert,
  SlidersHorizontal,
  TriangleAlert,
} from "lucide-react";
import { CaseWorkflow } from "./case-workflow";
import { LinkedAlerts } from "./linked-alerts";
import "./incident-workspace.css";
import {
  AnalystActor,
  CommandResult,
  EventRow,
  Incident,
  Sample,
  Snap,
  classificationLabels,
  pct,
  read,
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
  const level = value.toLowerCase();
  const SeverityIcon = { critical: ShieldAlert, high: TriangleAlert, medium: CircleAlert, low: Info, informational: Info }[level];
  return <span className={"badge " + level}>{SeverityIcon && <SeverityIcon size={12} aria-hidden="true" />}{title(value)}</span>;
}
function time(iso?: string | null) {
  return iso && !Number.isNaN(Date.parse(iso)) ? iso.slice(11, 19) : "Unavailable";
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
                <th>Simulated event · UTC</th>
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

function alertHref(id: string, run: number) {
  return "#alerts?" + new URLSearchParams({ alert: id, run: String(run) });
}

function caseHref(id: string, run: number) {
  return "#investigation?" + new URLSearchParams({ incident: id, run: String(run) });
}

const investigationLabels: Record<string, string> = {
  primary_observation: "Primary gateway observation",
  redundant_path: "Redundant path inspected",
  backup_observation: "Backup gateway observation",
  plan_revision: "Investigation plan revised",
  horizon_preview: "Horizon preview requested",
  conclusion: "Investigation concluded",
};
const investigationOutcomes: Record<string, string> = {
  proposed_plan: "Proposed plan",
  human_review: "Human review",
  insufficient_evidence: "Insufficient evidence",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function gatewayLabel(device: string) {
  if (device === "gateway") return "Primary gateway";
  if (device === "standby") return "Backup gateway";
  return title(device);
}

function investigationStepLabel({ stage, evidence }: EventRow["details"]) {
  if (typeof stage !== "string") return "Investigation step";
  if ((stage === "primary_observation" || stage === "backup_observation") && Array.isArray(evidence)) {
    const observation = evidence.find((item) => isRecord(item) && item.kind === "observation");
    if (typeof observation?.device === "string") return gatewayLabel(observation.device) + " observation";
  }
  return investigationLabels[stage] ?? "Investigation step";
}

function SampleEvidence({ run, device, sampleId }: { run: number; device: string; sampleId: number }) {
  const [result, setResult] = useState<{ sample?: Sample; error?: string } | null>(null);
  const [opened, setOpened] = useState(false);
  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ run: String(run), device, after: String(sampleId - 1), limit: "1" });
    read<Sample[]>("telemetry?" + query, controller.signal).then((rows) => {
      if (!controller.signal.aborted) setResult({ sample: rows.find((row) => row.id === sampleId) });
    }).catch((reason) => {
      if (!controller.signal.aborted) setResult({ error: String(reason) });
    });
    return () => controller.abort();
  }, [run, device, sampleId, opened]);
  return (
    <details onToggle={(event) => { if (event.currentTarget.open) setOpened(true); }}>
      <summary>Inspect sample #{sampleId}</summary>
      {!result ? <p role="status">Loading saved observation…</p>
        : result.error ? <p role="alert">{result.error}</p>
        : result.sample ? <pre>{JSON.stringify(result.sample, null, 2)}</pre>
        : <p>This saved observation is unavailable.</p>}
    </details>
  );
}

function InvestigationStep({ details }: { details: EventRow["details"] }) {
  const evidence = Array.isArray(details.evidence) ? details.evidence.filter(isRecord) : [];
  const outcome = typeof details.preview_status === "string" ? investigationOutcomes[details.preview_status] : undefined;
  return (
    <div className="iw-investigation-step">
      {typeof details.message === "string" && <p>{details.message}</p>}
      {outcome && <span className="iw-investigation-outcome">{outcome}</span>}
      {evidence.map((item, index) => {
        if (item.kind === "topology" && typeof item.service === "string") {
          const paths = Array.isArray(item.redundant_devices) ? item.redundant_devices.filter((device): device is string => typeof device === "string") : [];
          return <div className="iw-evidence-ref" key={index}>
            <span>Modeled service · {title(item.service)}</span>
            {paths.length > 0 && <small>{paths.map(gatewayLabel).join(" · ")}</small>}
          </div>;
        }
        if (item.kind !== "observation" || typeof item.device !== "string" || typeof item.run_id !== "number"
          || typeof item.sample_id !== "number") return null;
        return <div className="iw-evidence-ref" key={index}>
          <span>{gatewayLabel(item.device)} · sample #{item.sample_id}
            {typeof item.flagged === "boolean" && (item.flagged ? " · Flagged" : " · Clear")}
          </span>
          {typeof item.simulated_at === "string" && <small>Simulated {utcTimestamp(item.simulated_at)}</small>}
          {typeof item.received_at === "string" && <small>Received {utcTimestamp(item.received_at)}</small>}
          <div className="iw-evidence-links">
            {typeof item.alert_id === "string"
              ? <a className="link" href={alertHref(item.alert_id, item.run_id)}>Alert {item.alert_id}</a>
              : <SampleEvidence run={item.run_id} device={item.device} sampleId={item.sample_id} />}
            {typeof item.incident_id === "string" && <a className="link" href={caseHref(item.incident_id, item.run_id)}>Case {item.incident_id}</a>}
          </div>
        </div>;
      })}
    </div>
  );
}

const interlockStages: Record<string, string> = {
  preflight: "Interlock preflight",
  verification: "Interlock verification",
};
const interlockOutcomes: Record<string, string> = {
  allowed: "Allowed",
  blocked: "Blocked",
  verified: "Verified",
  review: "Analyst review",
  rolled_back: "Rolled back",
};
const interlockChecks: Record<string, string> = {
  approval_revision: "Approval revision",
  device_state: "Device state",
  overlapping_actions: "Overlapping actions",
  combined_service_limits: "Combined service limits",
  combined_risk_limit: "Combined risk limit",
  preflight_passed: "Preflight passed",
  independent_verification: "Independent verification",
};

function interlockHeading(stage: unknown) {
  return typeof stage === "string" ? interlockStages[stage] ?? "Interlock decision" : "Interlock decision";
}

function interlockRows(value: unknown) {
  return Array.isArray(value) ? value.filter(isRecord) : [];
}

function InterlockEvidence({ evidence, run }: { evidence: Record<string, unknown>; run: number }) {
  const changes = interlockRows(evidence.device_changes);
  const flags = interlockRows(evidence.new_flags);
  const activeGroups = interlockRows(evidence.active_response_groups);
  const overlaps = [...activeGroups, ...interlockRows(evidence.overlapping_actions)];
  const serviceLimits = isRecord(evidence.service_limits) ? Object.entries(evidence.service_limits) : [];
  const breaches = serviceLimits.filter((entry): entry is [string, { before: number; combined: number; floor: number }] => {
    const limit = entry[1];
    return isRecord(limit) && typeof limit.before === "number" && typeof limit.combined === "number" &&
      typeof limit.floor === "number" && limit.combined < limit.floor;
  });
  const observedBreaches = Array.isArray(evidence.observed_floor_breaches)
    ? evidence.observed_floor_breaches.filter((service): service is string => typeof service === "string") : [];
  const risks = isRecord(evidence.combined_residual_risk)
    ? Object.values(evidence.combined_residual_risk).filter((risk): risk is number => typeof risk === "number") : [];
  const risk = risks.length ? Math.max(...risks) : evidence.observed_mean_residual_60s;
  const limit = risks.length ? evidence.risk_limit : evidence.residual_budget;
  return <>
    {changes.map((change) => typeof change.device === "string" && typeof change.before === "number" &&
      typeof change.after === "number" && (
        <span className="iw-evidence-ref" key={change.device}>
          {gatewayLabel(change.device)} capacity · {pct(change.before)} → {pct(change.after)}
        </span>
      ))}
    {flags.map((flag) => typeof flag.device === "string" && isRecord(flag.after) &&
      typeof flag.after.sample_id === "number" && (
        <div className="iw-evidence-ref" key={flag.device}>
          <span>{gatewayLabel(flag.device)} · Flagged sample #{flag.after.sample_id}</span>
          <SampleEvidence run={run} device={flag.device} sampleId={flag.after.sample_id} />
        </div>
      ))}
    {overlaps.map((overlap, index) => typeof overlap.device === "string" && typeof overlap.action === "string" && (
      <div className="iw-evidence-ref" key={index}>
        <span>Active control · {gatewayLabel(overlap.device)} · {title(overlap.action)}</span>
        {Array.isArray(overlap.services) && <small>Shared services · {overlap.services.filter((service): service is string =>
          typeof service === "string").map(title).join(", ")}</small>}
        {typeof overlap.incident_id === "string" && (
          <a className="link" href={caseHref(overlap.incident_id, run)}>Case {overlap.incident_id}</a>
        )}
      </div>
    ))}
    {breaches.map(([service, state]) => <span className="iw-evidence-ref" key={service}>
      {title(service)} · {pct(state.before)} → {pct(state.combined)} · minimum {pct(state.floor)}
    </span>)}
    {observedBreaches.length > 0 && <span className="iw-evidence-ref">
      Observed floor breaches · {observedBreaches.map(title).join(", ")}
    </span>}
    {typeof risk === "number" && typeof limit === "number" && <span className="iw-evidence-ref">
      {risks.length ? "Highest combined residual risk" : "Observed residual risk"} · {risk.toFixed(3)} · limit {limit.toFixed(3)}
    </span>}
    {evidence.lease_set_restored === true && <span className="iw-evidence-ref">Prior control set restored</span>}
  </>;
}

function InterlockDecision({ details, run }: { details: Record<string, unknown>; run: number }) {
  const outcome = typeof details.outcome === "string" ? details.outcome : "";
  const check = typeof details.check === "string" ? interlockChecks[details.check] ?? title(details.check) : "Unavailable";
  return (
    <div className="iw-interlock-decision">
      <span className="iw-investigation-outcome" data-interlock-outcome={outcome}>
        {interlockOutcomes[outcome] ?? "Outcome unavailable"}
      </span>
      <dl className="iw-interlock-facts">
        <div><dt>Deciding check</dt><dd>{check}</dd></div>
        {typeof details.plan_id === "string" && typeof details.group_id !== "string" && (
          <div><dt>Reviewed plan ID</dt><dd className="record-id">{details.plan_id}</dd></div>
        )}
      </dl>
      {typeof details.reason === "string" && <p>{details.reason}</p>}
      {isRecord(details.evidence) && <InterlockEvidence evidence={details.evidence} run={run} />}
    </div>
  );
}

export function Timeline({
  events, run, analystMode = false, onResponseEvidence, onReviewPlan,
}: {
  events: EventRow[];
  run: number;
  analystMode?: boolean;
  onResponseEvidence?: (reference: string) => void;
  onReviewPlan?: () => void;
}) {
  if (!events.length)
    return <p className="empty">No audit events to display.</p>;
  return (
    <ol className="timeline">
      {events.map((e) => {
        const actor = e.details.actor;
        const note = e.details.note ?? e.details.reason;
        const investigation = e.event === "investigation_step";
        const interlock = e.event === "interlock_decision";
        const responseReference = typeof e.details.group_id === "string" ? e.details.group_id
          : e.event === "response_approved" && typeof e.details.plan_id === "string" ? e.details.plan_id : undefined;
        return (
          <li key={e.seq}>
            <div>
              <strong>{interlock ? interlockHeading(e.details.stage) : investigation ? investigationStepLabel(e.details) : title(e.event)}</strong>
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
            {!interlock && typeof note === "string" && note && <p className="case-history-note">{note}</p>}
            {investigation && <InvestigationStep details={e.details} />}
            {interlock && <InterlockDecision details={e.details} run={run} />}
            {onResponseEvidence && responseReference && (
              <button className="iw-text-link" onClick={() => onResponseEvidence(responseReference)}>
                View Horizon response evidence <ChevronRight size={14} />
              </button>
            )}
            {interlock && e.details.outcome === "blocked" && onReviewPlan && (
              <button className="iw-text-link" onClick={onReviewPlan}>
                Open Horizon for a fresh preview <ChevronRight size={14} />
              </button>
            )}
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

export function IncidentHeading({
  incident: i,
  snap,
}: {
  incident: Incident;
  snap: Snap;
}) {
  const eventTime = time(i.latest.time);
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
            {eventTime === "Unavailable" ? "Simulated event · Unavailable" : "Simulated " + eventTime + " UTC"}
          </span>
        </div>
      </div>
      <Badge value={i.priority.level} />
    </div>
  );
}

const deviceName = (snap: Snap, i: Incident) =>
  snap.devices.find((device) => device.id === i.device)?.name ?? i.device;

const incidentPageSize = 25;
const responseStates = ["new", "detected", "triaged", "response_selected", "executing", "verifying", "contained",
  "verification_failed", "rolled_back", "human_review", "recovered"];
const emptyIncidentFilters = { q: "", severity: "", device: "", response: "", case_status: "", classification: "", owner: "" };
type IncidentRow = Incident & { seq: number };

export function IncidentQueue({
  snap, runId, archived, selected, analystMode = false, actor = null, choose, open, compare,
}: {
  snap: Snap;
  runId: number;
  archived: boolean;
  selected?: Incident;
  analystMode?: boolean;
  actor?: AnalystActor | null;
  choose: (id: string) => void;
  open: (id: string, runId?: number) => void;
  compare: (id: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState(emptyIncidentFilters);
  const [sort, setSort] = useState("newest");
  const [selection, setSelection] = useState("");
  const [cursors, setCursors] = useState<(number | null)[]>([null]);
  const [rows, setRows] = useState<IncidentRow[]>([]);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const after = cursors.at(-1) ?? null;
  const revision = archived ? undefined : snap.audit[0]?.seq;

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ run: String(runId), limit: String(incidentPageSize + 1), sort });
    if (after !== null) params.set("after", String(after));
    for (const [field, value] of Object.entries(filters)) {
      if (value) params.set(field, value);
    }
    read<IncidentRow[]>("incidents?" + params, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setRows(result);
      setError("");
      setPending(false);
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return;
      setError(String(failure));
      setPending(false);
    });
    return () => controller.abort();
  }, [after, filters, retry, revision, runId, sort]);

  const visible = rows.slice(0, incidentPageSize);
  const selectedId = selection || selected?.id;
  const active = pending || error ? undefined : visible.find((i) => i.id === selectedId) ?? visible[0];
  const hasFilters = Object.values(filters).some(Boolean);
  const caseFilters = analystMode || archived;
  const resetPaging = () => {
    setCursors([null]);
    setSelection("");
    setError("");
    setPending(true);
  };
  const updateFilter = (name: keyof typeof filters, value: string) => {
    if (filters[name] === value) return;
    resetPaging();
    setFilters((current) => ({ ...current, [name]: value }));
  };
  const clearFilters = () => {
    resetPaging();
    setSearch("");
    setFilters(emptyIncidentFilters);
  };

  return (
    <div className="iq">
      <section className="iq-sheet" aria-labelledby="iq-heading">
        <header className="iq-heading">
          <div><ListFilter size={18} aria-hidden="true" /><h2 id="iq-heading">Incident queue</h2></div>
          <span>{visible.length} {visible.length === 1 ? "incident" : "incidents"} on this page</span>
        </header>
        <div className="iq-tools">
          <label className="iq-search">
            <Search size={16} aria-hidden="true" />
            <input type="search" aria-label="Search incidents" placeholder="Search incidents, assets or owners"
              value={search} maxLength={120} onChange={(event) => {
                setSearch(event.target.value);
                updateFilter("q", event.target.value.trim());
              }} />
          </label>
          <label>Priority
            <select value={filters.severity} onChange={(event) => updateFilter("severity", event.target.value)}>
              <option value="">All priorities</option>
              {["Critical", "High", "Medium", "Low", "Informational"].map((level) => <option key={level}>{level}</option>)}
            </select>
          </label>
          <label>Device
            <select value={filters.device} onChange={(event) => updateFilter("device", event.target.value)}>
              <option value="">All devices</option>
              {snap.devices.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
            </select>
          </label>
          <label>Response state
            <select value={filters.response} onChange={(event) => updateFilter("response", event.target.value)}>
              <option value="">All states</option>
              {responseStates.map((state) => <option key={state} value={state}>{title(state)}</option>)}
            </select>
          </label>
          {caseFilters && <>
            <label>Case status
              <select value={filters.case_status} onChange={(event) => updateFilter("case_status", event.target.value)}>
                <option value="">All cases</option>
                {["new", "investigating", "escalated", "resolved"].map((state) => <option key={state} value={state}>{title(state)}</option>)}
              </select>
            </label>
            <label>Classification
              <select value={filters.classification} onChange={(event) => updateFilter("classification", event.target.value)}>
                <option value="">All classifications</option>
                {Object.entries(classificationLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label>Assigned to
              <select value={filters.owner} onChange={(event) => updateFilter("owner", event.target.value)}>
                <option value="">All owners</option>
                <option value="mine" disabled={!actor}>Assigned to me</option>
                <option value="unassigned">Unassigned</option>
              </select>
            </label>
          </>}
          <label className="iq-sort"><span><ArrowDownWideNarrow size={13} />Sort incidents</span>
            <select value={sort} onChange={(event) => {
              if (event.target.value !== sort) { resetPaging(); setSort(event.target.value); }
            }}>
              <option value="newest">Newest created</option>
              <option value="oldest">Oldest created</option>
            </select>
          </label>
          {hasFilters && <button className="iq-reset" onClick={clearFilters}>Clear filters</button>}
        </div>
        {pending ? <div className="iq-empty"><p role="status">Loading incidents…</p></div>
          : error ? <div className="iq-empty"><p role="alert">{error}</p><button className="iq-reset" onClick={() => {
            setPending(true); setRetry((value) => value + 1);
          }}>Retry</button></div>
          : visible.length ? <div className="iq-scroll" role="region" tabIndex={0} aria-label="Scrollable incident queue">
          <table className="iq-table" aria-label="Matching incidents">
            <thead><tr>
              <th><span className="sr-only">Selection</span></th>
              <th>Incident</th><th title="Operational priority combines detector evidence, signal severity, device criticality, dependent services and repetition.">Priority</th>
              <th title="The strongest modeled telemetry demand contributes up to 20 points to the operational priority.">Signal severity</th>
              <th>Affected asset</th><th>Classification</th><th>Case status</th><th>Assigned analyst</th>
              <th>Response state</th><th>Latest event <small>Simulated · UTC</small></th><th>Received <small>Actual · UTC</small></th>
            </tr></thead>
            <tbody>{visible.map((i) => (
              <tr key={i.id} className={active?.id === i.id ? "iq-selected" : undefined}>
                <td><input type="radio" name="selected-incident" checked={i.id === active?.id}
                  aria-label={"Select " + i.id} onChange={() => { setSelection(i.id); if (!archived) choose(i.id); }} /></td>
                <td><button className="iq-incident-link" onClick={() => open(i.id, runId)}>{signalName(i)}</button>
                  <small className="iq-id">{i.id}</small></td>
                <td><Badge value={i.priority.level} /><small>{i.priority.score} / 100</small></td>
                <td>{i.priority.factors.severity === undefined ? "Unavailable" : i.priority.factors.severity + " / 20"}</td>
                <td>{deviceName(snap, i)}</td>
                <td>{i.case ? classificationLabels[i.case.classification] : "—"}</td>
                <td>{i.case ? <Badge value={i.case.status} /> : "—"}</td>
                <td>{i.case ? i.case.assignee ?? "Unassigned" : "—"}</td>
                <td><Badge value={i.state} /></td>
                <td><QueueTime value={i.latest.time} /></td>
                <td><QueueTime value={i.received_at} /></td>
              </tr>
            ))}</tbody>
          </table>
        </div> : <div className="iq-empty">
          <Shield size={23} aria-hidden="true" />
          <h3>{hasFilters ? "No matching incidents" : "No incidents on this page"}</h3>
          {hasFilters && <p>Change the filters or search terms to see other cases.</p>}
        </div>}
        <div className="data-pagination">
          <span>Page {cursors.length}</span>
          <button aria-label="Previous incident page" title="Previous incident page" disabled={cursors.length === 1 || pending} onClick={() => {
            setPending(true); setCursors((current) => current.slice(0, -1));
          }}><ChevronLeft size={16} /></button>
          <button aria-label="Next incident page" title="Next incident page" disabled={rows.length <= incidentPageSize || pending || Boolean(error)} onClick={() => {
            setPending(true); setCursors((current) => [...current, visible[incidentPageSize - 1].seq]);
          }}><ChevronRight size={16} /></button>
        </div>
        {!caseFilters && <p className="iq-footnote">Classification, case status and assignment are available in analyst mode.</p>}
      </section>
      {active && <section className="iq-selection" aria-label="Selected incident">
        <div><span className="iq-meta">Selected incident</span><strong>{signalName(active)}</strong><small>{active.id} · {deviceName(snap, active)}</small></div>
        <div className="iw-actions">{!archived && <button onClick={() => compare(active.id)}>Compare responses</button>}
          <button className="primary" onClick={() => open(active.id, runId)}>Open investigation <ArrowUpRight size={14} /></button></div>
      </section>}
    </div>
  );
}

function QueueTime({ value }: { value: string | null | undefined }) {
  const formatted = utcTimestamp(value);
  if (!value || formatted === "Unavailable") return <span className="iw-muted">Unavailable</span>;
  return <time className="iq-date" dateTime={value}>{formatted.replace(/ UTC$/, "")}</time>;
}

const caseTabs = ["Overview", "Evidence", "Timeline", "Analyst notes", "Response"] as const;
type CaseTab = (typeof caseTabs)[number];

type ResponseEvidenceGroup = {
  group_id: string;
  run: number;
  state: string;
  incident_ids: string[];
  actions: Record<string, string>;
  approval: {
    plan_id: string;
    revision: string;
    reviewed_tick: number;
    actor: string;
    role: string;
    note: string;
    approved_at: string;
    cases: { id: string; device: string; sample_id: number; case_version: number }[];
    plan: Record<string, unknown>;
  } | null;
  verification: Record<string, unknown> | null;
  verified_at?: string | null;
  rollback: Record<string, unknown> | null;
  interlock?: Record<string, unknown>[];
};

function ResponseEvidence({
  id, run, revision, reference,
}: {
  id: string;
  run: number;
  revision?: number;
  reference?: string;
}) {
  const [state, setState] = useState<{ groups: ResponseEvidenceGroup[]; error?: string }>();
  const target = useRef<HTMLElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    read<{ groups: ResponseEvidenceGroup[] }>(
      "incidents/" + encodeURIComponent(id) + "/response-evidence?run=" + run,
      controller.signal,
    ).then((result) => {
      if (!controller.signal.aborted) setState(result);
    }).catch((reason) => {
      if (!controller.signal.aborted) setState({ groups: [], error: String(reason) });
    });
    return () => controller.abort();
  }, [id, run, revision]);
  const selected = reference ? state?.groups.find((item) =>
    item.group_id === reference || item.approval?.plan_id === reference) : undefined;
  useEffect(() => {
    if (selected?.group_id) target.current?.focus();
  }, [selected?.group_id]);
  return (
    <section className="iw-panel">
      <h2>Horizon response evidence</h2>
      {!state ? <p role="status">Loading recorded responses…</p>
        : state.error ? <p role="alert">{state.error}</p>
        : !state.groups.length ? <p>No Horizon response group was recorded for this case.</p>
        : state.groups.map((group) => {
          const approval = group.approval;
          const verification = group.verification;
          const rollback = group.rollback;
          const focused = selected?.group_id === group.group_id;
          const verified = verification?.verified;
          const restored = rollback?.verified ?? rollback?.lease_set_restored;
          return <article className="iw-response-group" key={group.group_id}
            ref={focused ? target : undefined} tabIndex={-1}>
            <div className="iw-panel-head">
              <h3>Response group <span className="record-id">{group.group_id}</span></h3>
              <Badge value={group.state} />
            </div>
            {approval ? <>
              <dl className="iw-facts">
                <div><dt>Approved plan ID</dt><dd className="record-id">{approval.plan_id}</dd></div>
                <div><dt>Approved by</dt><dd>{approval.actor} · {title(approval.role)}</dd></div>
                <div><dt>Reviewed window</dt><dd>{approval.reviewed_tick}</dd></div>
                <div><dt>Recorded approval time</dt><dd>
                  <time dateTime={approval.approved_at}>{utcTimestamp(approval.approved_at)}</time>
                </dd></div>
                <div><dt>Plan revision</dt><dd className="record-id">{approval.revision}</dd></div>
                <div><dt>Horizon model</dt><dd>{typeof approval.plan.model_version === "string" ? approval.plan.model_version : "Unavailable"}</dd></div>
              </dl>
              <p className="iw-approval-note">{approval.note}</p>
              <div className="iw-evidence-refs">
                {approval.cases.map((item) => <div className="iw-evidence-ref" key={item.id}>
                  <span>{item.id === id ? item.id : <a className="link" href={caseHref(item.id, group.run)}>{item.id}</a>}
                    {group.actions[item.id] && <> · {title(group.actions[item.id])}</>}</span>
                  <small>Case version {item.case_version}</small>
                  <SampleEvidence run={group.run} device={item.device} sampleId={item.sample_id} />
                </div>)}
              </div>
              <details className="iw-json" open={focused || undefined}>
                <summary>Approved Horizon plan</summary>
                <pre>{JSON.stringify(approval.plan, null, 2)}</pre>
              </details>
            </> : <p className="iw-intro">The exact approved plan is unavailable for this response group.</p>}
            {group.interlock && group.interlock.length > 0 && (
              <section className="iw-interlock-history">
                <h3>Interlock decisions</h3>
                {group.interlock.map((decision, index) => (
                  <div className="iw-interlock-record" key={index}>
                    <strong>{interlockHeading(decision.stage)}</strong>
                    <InterlockDecision details={decision} run={group.run} />
                    {isRecord(decision.evidence) && (
                      <details className="iw-json">
                        <summary>Interlock check evidence</summary>
                        <pre>{JSON.stringify(decision.evidence, null, 2)}</pre>
                      </details>
                    )}
                  </div>
                ))}
              </section>
            )}
            {verification ? <details className="iw-json">
              <summary>Verification readback{typeof verified === "boolean" && (verified ? " · Passed" : " · Failed")}</summary>
              {group.verified_at && <p className="iw-intro">Recorded {utcTimestamp(group.verified_at)}</p>}
              <pre>{JSON.stringify(verification, null, 2)}</pre>
            </details> : <p className="iw-intro">Verification readback is unavailable.</p>}
            {rollback && <details className="iw-json">
              <summary>Rollback evidence{typeof restored === "boolean" && (restored ? " · Lease set restored" : " · Lease set differs")}</summary>
              {typeof rollback.recorded_at === "string" && <p className="iw-intro">Recorded {utcTimestamp(rollback.recorded_at)}
                {typeof rollback.actor === "string" && <> · {rollback.actor}</>}
              </p>}
              <pre>{JSON.stringify(rollback, null, 2)}</pre>
            </details>}
          </article>;
        })}
    </section>
  );
}

export function IncidentWorkspace({
  incident: i, snap, events, runId, archived, analystMode, actor, busy, command, openHorizon, openPlaybooks,
  historyLoading = false,
}: {
  incident: Incident;
  snap: Snap;
  events: EventRow[];
  runId: number;
  archived: boolean;
  analystMode: boolean;
  actor: AnalystActor | null;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
  openHorizon: () => void;
  openPlaybooks: () => void;
  historyLoading?: boolean;
}) {
  const [tab, setTab] = useState<CaseTab>("Overview");
  const [responseReference, setResponseReference] = useState<string>();
  const liveSource = archived ? undefined : snap.telemetry.find((sample) => sample.id === i.last_sample && sample.device === i.device);
  const fetchSource = !archived && liveSource === undefined;
  const [extraReceipt, setExtraReceipt] = useState<{ sample: number; value?: string | null; failed?: boolean } | null>(null);
  useEffect(() => {
    if (!fetchSource) return;
    const controller = new AbortController();
    const sampleId = i.last_sample;
    const params = new URLSearchParams({ run: String(runId), device: i.device, after: String(sampleId - 1), limit: "1" });
    read<Sample[]>("telemetry?" + params.toString(), controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted) setExtraReceipt({ sample: sampleId, value: rows.find((r) => r.id === sampleId)?.received_at });
      })
      .catch(() => { if (!controller.signal.aborted) setExtraReceipt({ sample: sampleId, failed: true }); });
    return () => controller.abort();
  }, [fetchSource, i.last_sample, i.device, runId]);
  const fetched = extraReceipt?.sample === i.last_sample ? extraReceipt : null;
  const receipt = archived ? i.received_at : liveSource ? liveSource.received_at : fetched?.value;
  const receiptDisplay = fetchSource && !fetched ? "Loading…"
    : fetchSource && fetched?.failed ? "Could not load receipt time" : utcTimestamp(receipt);
  const history = events.filter((event) => event.incident === i.id);
  const notes = history.filter((event) => typeof event.details.note === "string");
  const asset = snap.devices.find((item) => item.id === i.device);
  const isOverview = tab === "Overview";
  const detection: Incident["detection"] & { scores?: Record<string, number> } = i.detection;
  const recent = history.slice(-6).reverse();
  const eligibleInvestigation = runId === snap.run.id && !archived && analystMode && actor && i.case && i.case.status !== "resolved"
    && (i.device === "gateway" || i.device === "standby");
  const mayInvestigate = eligibleInvestigation && i.case?.assignee === actor.username
    && (i.case.status !== "escalated" || actor.role === "lead");
  const verification = [
    { name: "Containment probe", result: i.verification },
    { name: "Joint verification", result: i.temporal_verification },
    { name: "Rollback readback", result: i.rollback_verification },
    { name: "Recovery readback", result: i.recovery_verification },
  ].filter((entry) => entry.result);

  return <div className="iw">
    <header className="iw-header">
      <IncidentHeading incident={i} snap={snap} />
      <div className="iw-subhead"><span>Response <b>{title(i.state)}</b></span>
        {i.case && <><span>Case <b>{title(i.case.status)}</b></span><span className="iw-owner">Owner <b>{i.case.assignee ?? "Unassigned"}</b></span></>}
        <span>Priority <b>{i.priority.score} / 100</b></span>
        {!archived && analystMode && i.case && <button className="iw-text-link" onClick={() =>
          document.getElementById("case-workflow-heading")?.focus()}>Case workflow <ChevronRight size={14} /></button>}
      </div>
    </header>
    <div className="iw-tabs" role="group" aria-label="Case workspace sections">
      {caseTabs.map((label) => <button key={label} aria-pressed={tab === label}
        className={tab === label ? "iw-tab-current" : ""} onClick={() => {
          setResponseReference(undefined);
          setTab(label);
        }}>{label}
        {label === "Analyst notes" && notes.length > 0 && <span>{notes.length}</span>}
      </button>)}
    </div>
    <div className="iw-layout">
      <div className="iw-main">
        {isOverview && <>
          {eligibleInvestigation && <section className="iw-panel">
            <h2>Agentic investigation</h2>
            <p>Check gateway observations and the redundant path, then request a Horizon preview from the evidence.</p>
            {mayInvestigate ? <button className="primary" disabled={busy} onClick={async () => {
              const result = await command("incidents/" + encodeURIComponent(i.id) + "/investigate", { run_id: runId });
              if (result) setTab("Timeline");
            }}>Run read-only investigation</button>
              : <p>{i.case?.assignee ? "The assigned operator can run the investigation." : "Claim this case to run the investigation."}</p>}
          </section>}
          <section className="iw-panel">
            <h2>Latest detection</h2>
            <p className="iw-intro">The {i.device} observation met the hybrid detection threshold. This incident groups {i.count} related {i.count === 1 ? "observation" : "observations"}.</p>
            <dl className="iw-facts">
              <div><dt>Detection score</dt><dd><span title="The weighted combination of model votes, rules and anomaly scores. This score is compared with a validation threshold.">{detection.score.toFixed(3)}</span><small>Threshold {detection.threshold.toFixed(3)}</small></dd></div>
              <div><dt>Signal</dt><dd>{signalName(i)}</dd></div>
              <div><dt>Simulated event time</dt><dd><time dateTime={i.latest.time}>{utcTimestamp(i.latest.time)}</time></dd></div>
              <div><dt>Receipt time</dt><dd><time dateTime={receipt ?? undefined}>{receiptDisplay}</time></dd></div>
            </dl>
            <button className="iw-text-link" onClick={() => setTab("Evidence")}>Inspect detection evidence <ChevronRight size={14} /></button>
          </section>
          <section className="iw-panel">
            <h2>Affected assets</h2>
            <div className="iw-asset"><Network size={21} /><div><strong>{asset?.name ?? i.device}</strong><small>{asset?.category ?? "Device"} · {i.device}</small></div></div>
            <h3>Dependent services</h3><div className="iw-chips">{i.priority.downstream.map((service) => <span key={service}>{title(service)}</span>)}
              {!i.priority.downstream.length && <small>No dependent services recorded.</small>}</div>
          </section>
        </>}
        {tab === "Evidence" && <>
          <section className="iw-panel">
            <h2>Linked alerts</h2>
            <LinkedAlerts scope="incident_id" id={i.id} run={runId} revision={i.last_sample} />
          </section>
          <section className="iw-panel">
            <h2>Detection evidence</h2>
            <p className="iw-intro">Largest normalized deviations from the benign feature baseline for the latest observation.</p>
            <div className="iw-overflow"><table className="iw-data"><thead><tr><th>Feature</th><th>Observed</th><th>Normal baseline (median)</th></tr></thead>
              <tbody>{detection.evidence.map((e) => <tr key={e.feature}><td>{evidenceLabel(e.feature)}</td><td>{e.value}</td><td>{e.baseline}</td></tr>)}</tbody>
            </table></div>
            <h3>Detector scores</h3>
            <p>{detection.votes} of 4 component detectors flagged the window.</p>
            {detection.scores ? <dl className="iw-rows">{Object.entries(detection.scores).map(([name, score]) =>
              <div key={name}><dt>{({ global_if: "Global Isolation Forest", device_if: "Device Isolation Forest", random_forest: "Random forest", hybrid: "Hybrid", rules: "Rules" } as Record<string, string>)[name] ?? title(name)}</dt><dd>{score.toFixed(3)}</dd></div>)}</dl> :
              <p>Component scores are unavailable for this observation.</p>}
            <h3>Priority factors</h3><dl className="iw-rows">{Object.entries(i.priority.factors).map(([name, value]) => <div key={name}><dt>{title(name)}</dt><dd>{value}</dd></div>)}</dl>
          </section>
          <section className="iw-panel"><h2>Stored synthetic telemetry</h2>
            <dl className="iw-facts"><div><dt>Sample</dt><dd>#{i.last_sample}</dd></div><div><dt>Device</dt><dd>{deviceName(snap, i)}</dd></div>
              <div><dt>Simulated event time</dt><dd>{utcTimestamp(i.latest.time)}</dd></div><div><dt>Receipt time</dt><dd>{receiptDisplay}</dd></div></dl>
            <details className="iw-json"><summary>Raw synthetic telemetry</summary><pre>{JSON.stringify(i.latest, null, 2)}</pre></details>
          </section>
        </>}
        {(isOverview || tab === "Timeline") && <section className="iw-panel">
          <div className="iw-panel-head"><h2>Incident timeline</h2>
            {isOverview && history.length > recent.length && <button className="iw-text-link" onClick={() => setTab("Timeline")}>View all {history.length} events <ChevronRight size={14} /></button>}
          </div>
          {historyLoading && history.length === 0 ? <p role="status">Loading incident history…</p> :
            <Timeline events={isOverview ? recent : [...history].reverse()} run={runId} analystMode={analystMode || archived}
              onReviewPlan={!archived && analystMode ? openHorizon : undefined}
              onResponseEvidence={(reference) => {
                setResponseReference(reference);
                setTab("Response");
              }} />}
        </section>}
        {tab === "Analyst notes" && <section className="iw-panel"><h2>Analyst notes</h2>
          {historyLoading && !history.length ? <p role="status">Loading incident history…</p> : notes.length
            ? <div className="iw-notes">{[...notes].reverse().map((event) => <article key={event.seq}>
                <div><strong>{typeof event.details.actor === "string" ? event.details.actor : "Actor unavailable"}</strong><span>{title(event.event)}</span></div>
                <p>{String(event.details.note)}</p><small>Recorded action time · <time dateTime={event.occurred_at ?? undefined}>{utcTimestamp(event.occurred_at)}</time></small>
              </article>)}</div>
            : <p>{analystMode || archived ? "No attributed notes have been recorded for this case." : "Analyst notes are available in analyst mode."}</p>}
        </section>}
        {tab === "Response" && <>
          <section className="iw-panel"><h2>{archived ? "Recorded response" : "Response planning"}</h2>
            <dl className="iw-facts"><div><dt>Playbook</dt><dd>{title(i.playbook)}</dd></div><div><dt>Operational response state</dt><dd><Badge value={i.state} /></dd></div>
              <div><dt>{archived ? "Last recorded control" : "Current control"}</dt><dd>{title(i.policy)}</dd></div>
              <div><dt>{archived ? "Lease in archived record" : "Active policy lease"}</dt><dd>{i.lease_active ? "Yes" : "No"}</dd></div></dl>
            {!archived && <>
              <p>{analystMode ? "A case owner must review a current Horizon plan before approving a simulated control." : "The simulation can apply a feasible control automatically."}</p>
              <button className="iw-text-link" onClick={openHorizon}>Open Horizon <ArrowUpRight size={14} /></button>
            </>}
          </section>
          <ResponseEvidence key={i.id + ":" + runId} id={i.id} run={runId}
            revision={archived ? undefined : history.at(-1)?.seq} reference={responseReference} />
          <section className="iw-panel"><h2>Recovery and verification</h2>
            {verification.length === 0 ? <p>No verification readback is recorded for this incident.</p> : verification.map(({ name, result }) =>
              <details className="iw-json" key={name}><summary>{name}</summary><pre>{JSON.stringify(result, null, 2)}</pre></details>)}
            {!archived && <button className="iw-text-link" onClick={openPlaybooks}>Open recovery controls <ArrowUpRight size={14} /></button>}
          </section>
        </>}
      </div>
      <aside className="iw-aside" aria-label={archived ? "Recorded case details" : "Case details and actions"}>
        {!archived && analystMode && i.case && <CaseWorkflow key={i.id} incident={i} actor={actor} busy={busy} command={command} />}
        {archived && i.case && <section className="iw-panel">
          <h2>Recorded case</h2>
          <dl className="iw-rows">
            <div><dt>Case status</dt><dd><Badge value={i.case.status} /></dd></div>
            <div><dt>Assigned to</dt><dd>{i.case.assignee ?? "Unassigned"}</dd></div>
            <div><dt>Classification</dt><dd>{classificationLabels[i.case.classification]}</dd></div>
          </dl>
        </section>}
        <section className="iw-panel iw-aside-summary">
          <h2><SlidersHorizontal size={15} />Response details</h2>
          <dl className="iw-rows"><div><dt>Operational state</dt><dd>{title(i.state)}</dd></div><div><dt>{archived ? "Last recorded policy" : "Current policy"}</dt><dd>{title(i.policy)}</dd></div>
            <div><dt>Observations</dt><dd>{i.count}</dd></div></dl>
          {!archived && <>
            <button className="iw-text-link" onClick={openHorizon}>Review in Horizon <ArrowUpRight size={14} /></button>
            <button className="iw-text-link" onClick={openPlaybooks}>Open playbook <ArrowUpRight size={14} /></button>
          </>}
        </section>
      </aside>
    </div>
  </div>;
}
