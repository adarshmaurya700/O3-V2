import { type MouseEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { ArrowRight, ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { Badge, evidenceLabel, signalName } from "./incident-views";
import { type EventRow, type Sample, type Session, type Snap, type SocAlert, pct, read, title, utcTimestamp } from "./types";

const scoreLabels: Record<string, string> = {
  hybrid: "Hybrid score", random_forest: "Random forest vote", rules: "Rules score",
  device_if: "Device Isolation Forest", global_if: "Global Isolation Forest",
};
const scoreNotes: Record<string, string> = {
  hybrid: "Weighted detector output compared with a validation-selected threshold on synthetic data.",
  random_forest: "Positive-class vote from the supervised forest trained on synthetic windows.",
  rules: "Rule-based anomaly score before its contribution to the hybrid score is capped.",
  device_if: "Relative anomaly score for the device baseline.",
  global_if: "Relative anomaly score from the global baseline.",
};

export function Timestamp({ value }: { value?: string | null }) {
  return value && !Number.isNaN(new Date(value).getTime())
    ? <time dateTime={value}>{utcTimestamp(value)}</time>
    : <span className="missing-value">Unavailable</span>;
}

function assetName(snap: Snap, id: string) {
  return snap.devices.find((device) => device.id === id)?.name ?? id;
}

function EmptyRows({ columns, children }: { columns: number; children: ReactNode }) {
  return <tr><td className="table-empty" colSpan={columns}>{children}</td></tr>;
}

function LinkButton({ children, onClick }: { children: ReactNode; onClick: (event: MouseEvent<HTMLButtonElement>) => void }) {
  return <button className="link soc-link" onClick={onClick}>{children}</button>;
}

const alertPageSize = 25;
type AlertDetail = { alert: SocAlert; sample: Sample | null };
type OpenIncident = (incidentId: string, runId?: number) => void;

function DetailDrawer({ alertId, selected, snap, runId, archived, close, open }: {
  alertId: string; selected?: SocAlert; snap: Snap; runId: number; archived: boolean; close: () => void; open: OpenIncident;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [tab, setTab] = useState<"Overview" | "Stored telemetry">("Overview");
  const [detail, setDetail] = useState<AlertDetail | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => { if (element?.open) element.close(); };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    read<AlertDetail>("alerts/" + encodeURIComponent(alertId) + "?run=" + runId, controller.signal).then((value) => {
      if (!controller.signal.aborted) setDetail(value);
    }).catch((failure) => {
      if (!controller.signal.aborted) setError(String(failure));
    });
    return () => controller.abort();
  }, [alertId, runId]);
  const alert = detail?.alert ?? selected;
  const detection = alert?.detection;
  const sample = detail?.sample;
  const incidentId = alert?.incident_id;
  function dismiss() {
    dialog.current?.close();
    close();
  }
  function openCase() {
    if (!incidentId) return;
    dialog.current?.close();
    open(incidentId, runId);
  }
  return (
    <dialog ref={dialog} className="alert-drawer" aria-labelledby="alert-drawer-title" onCancel={(event) => {
      event.preventDefault();
      dismiss();
    }}>
      <div className="drawer-heading">
        <div><span className="field-label">{alertId} · Run {runId}{archived && " · Archived · Read-only"}</span>
          <h2 id="alert-drawer-title">{alert?.title ?? "Alert evidence"}</h2></div>
        <button className="soc-icon" aria-label="Close alert details" onClick={dismiss}><X size={18} /></button>
      </div>
      {alert && <div className="drawer-meta">
        <Badge value={alert.severity} />
        <span>{assetName(snap, alert.device)}</span>
        {incidentId && <LinkButton onClick={openCase}>{incidentId}<ArrowRight size={14} /></LinkButton>}
      </div>}
      {alert && <div className="soc-tabs" role="group" aria-label="Alert detail sections">
        {(["Overview", "Stored telemetry"] as const).map((item) => <button key={item} aria-pressed={tab === item} onClick={() => setTab(item)}>{item}</button>)}
      </div>}
      <div className="drawer-body">
        {!alert ? error ? <p role="alert">Could not load the alert. {error}</p> : <p role="status">Loading alert evidence…</p>
        : tab === "Overview" ? <>
          <h3>Detection explanation</h3>
          <p>{alert.reason}</p>
          <dl className="soc-facts">
            <div><dt>Alert review status</dt><dd><Badge value={alert.status} /></dd></div>
            {alert.disposition && <div><dt>Alert disposition</dt><dd>{title(alert.disposition)}</dd></div>}
            <div><dt>Source sample</dt><dd>{alert.sample_id == null ? "Unavailable" : "#" + alert.sample_id}</dd></div>
            <div><dt>Simulated event time</dt><dd><Timestamp value={alert.event_time} /></dd></div>
            <div><dt>Telemetry receipt time</dt><dd><Timestamp value={alert.received_at} /></dd></div>
            <div><dt>Alert recorded at</dt><dd><Timestamp value={alert.created_at} /></dd></div>
            <div><dt>Hybrid threshold</dt><dd>{detection?.threshold?.toFixed(3) ?? "Unavailable"}</dd></div>
          </dl>
          <h3>Model and rules scores</h3>
          {detection ? <div className="soc-table-scroll"><table>
            <thead><tr><th>Detector</th><th>Score</th></tr></thead>
            <tbody>{Object.entries(detection.scores ?? { hybrid: detection.score }).map(([key, value]) => (
              <tr key={key}><td><span title={scoreNotes[key]}>{scoreLabels[key] ?? title(key)}</span></td><td>{value.toFixed(3)}</td></tr>
            ))}</tbody>
          </table></div> : <p>Stored detector scores are unavailable.</p>}
          <h3>Largest deviations from baseline</h3>
          {detection?.evidence?.length ? <div className="soc-table-scroll"><table>
            <thead><tr><th>Feature</th><th>Observed</th><th>Benign median</th></tr></thead>
            <tbody>{detection.evidence.map(({ feature, value, baseline }) => <tr key={feature}><td>{evidenceLabel(feature)}</td><td>{value}</td><td>{baseline}</td></tr>)}</tbody>
          </table></div> : <p>Stored feature evidence is unavailable.</p>}
          <p className="soc-help">Scores are model outputs on synthetic data. They do not estimate real-world threat probability.</p>
        </> : error ? <p role="alert">Could not load the source observation. {error}</p>
          : !detail ? <p role="status">Loading the source observation…</p>
          : !sample ? <p>The source observation is unavailable.</p>
          : <>
            <h3>Synthetic observation · Window {sample.tick}</h3>
            <p>Stored feature-window summary from the simulator.</p>
            <dl className="soc-facts">
              <div><dt>Sample ID</dt><dd>{sample.id}</dd></div>
              <div><dt>Source device</dt><dd>{assetName(snap, sample.device)}</dd></div>
              <div><dt>Simulated event time</dt><dd><Timestamp value={sample.time} /></dd></div>
              <div><dt>Telemetry receipt time</dt><dd><Timestamp value={sample.received_at} /></dd></div>
            </dl>
            <pre>{JSON.stringify(sample, null, 2)}</pre>
          </>}
      </div>
      {alert && <footer className="drawer-footer">{incidentId
        ? <button className="primary" onClick={openCase}>Open related incident <ArrowRight size={15} /></button>
        : <span className="missing-value">Associated incident unavailable</span>}</footer>}
    </dialog>
  );
}

export function AlertSummaries({ snap, runId, archived, open, initialAlertId, onOpenAlert, onCloseAlert }: {
  snap: Snap; runId: number; archived: boolean; open: OpenIncident; initialAlertId?: string;
  onOpenAlert: (id: string, runId: number) => void; onCloseAlert: () => void;
}) {
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("");
  const [device, setDevice] = useState("");
  const [cursors, setCursors] = useState([0]);
  const [records, setRecords] = useState<SocAlert[]>([]);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const opener = useRef<HTMLButtonElement>(null);
  const after = cursors.at(-1) ?? 0;
  const latestSample = archived ? undefined : snap.telemetry[0]?.id;

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ run: String(runId), after: String(after), limit: String(alertPageSize + 1) });
    if (query.trim()) params.set("q", query.trim());
    if (severity) params.set("severity", severity);
    if (device) params.set("device", device);
    read<SocAlert[]>("alerts?" + params, controller.signal).then((alerts) => {
      if (!controller.signal.aborted) {
        setRecords(alerts);
        setError("");
        setPending(false);
      }
    }).catch((failure) => {
      if (!controller.signal.aborted) {
        setError(String(failure));
        setPending(false);
      }
    });
    return () => controller.abort();
  }, [after, query, severity, device, runId, latestSample, refresh]);

  const rows = records.slice(0, alertPageSize);
  const last = rows.at(-1);
  const hasFilters = Boolean(query.trim() || severity || device);
  const openAlert = (alert: SocAlert, origin: HTMLButtonElement) => {
    opener.current = origin;
    onOpenAlert(alert.id, alert.run);
  };
  const filtersChanged = () => {
    setCursors([0]);
    setPending(true);
    setError("");
  };

  return (
    <section className="panel data-panel">
      <div className="data-panel-heading"><div><h2>Recorded alerts</h2>
        <p>Each alert keeps the evidence from one flagged observation. Multiple alerts can belong to the same incident.</p>
      </div></div>
      <div className="data-toolbar">
        <label className="soc-search"><Search size={15} aria-hidden="true" />
          <input type="search" aria-label="Search alerts" placeholder="Search alerts or assets" value={query} maxLength={120}
            onChange={(event) => { setQuery(event.target.value); filtersChanged(); }} />
        </label>
        <label className="soc-filter">Severity<select value={severity} onChange={(event) => { setSeverity(event.target.value); filtersChanged(); }}>
          <option value="">All severities</option>
          {["Critical", "High", "Medium", "Low", "Informational"].map((level) => <option key={level}>{level}</option>)}
        </select></label>
        <label className="soc-filter">Device<select value={device} onChange={(event) => { setDevice(event.target.value); filtersChanged(); }}>
          <option value="">All devices</option>{snap.devices.map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
        </select></label>
      </div>
      <div className="soc-table-scroll" tabIndex={0} aria-label="Recorded alerts table" aria-busy={pending}><table>
        <thead><tr><th>Alert</th><th>Affected asset</th><th>Severity</th><th>Hybrid score</th><th>Alert review</th>
          <th>Associated incident</th><th>Simulated event time</th><th>Telemetry receipt time</th></tr></thead>
        <tbody>{pending ? <EmptyRows columns={8}>Loading recorded alerts…</EmptyRows>
          : error ? <EmptyRows columns={8}><span role="alert">{error} </span><LinkButton onClick={() => {
            setPending(true); setRefresh((value) => value + 1);
          }}>Retry</LinkButton></EmptyRows>
          : rows.length ? rows.map((alert) => (
            <tr key={alert.id}>
              <td><LinkButton onClick={(event) => openAlert(alert, event.currentTarget)}>{alert.title}</LinkButton>
                <small className="cell-detail">{alert.id}</small></td>
              <td>{assetName(snap, alert.device)}</td><td><Badge value={alert.severity} /></td>
              <td>{alert.detection?.score?.toFixed(3) ?? "Unavailable"}</td><td><Badge value={alert.status} /></td>
              <td>{alert.incident_id ? <LinkButton onClick={() => open(alert.incident_id!, alert.run)}>{alert.incident_id}</LinkButton> : "Unavailable"}</td>
              <td><Timestamp value={alert.event_time} /></td><td><Timestamp value={alert.received_at} /></td>
            </tr>
          )) : <EmptyRows columns={8}>{hasFilters
            ? "No recorded alerts match these filters."
            : "No alert records in this run. Previously stored cases remain available in Incidents."}</EmptyRows>}</tbody>
      </table></div>
      <div className="data-pagination">
        <span>Page {cursors.length}</span>
        <button aria-label="Previous alert page" title="Previous alert page" disabled={cursors.length < 2 || pending} onClick={() => {
          setPending(true); setCursors((current) => current.slice(0, -1));
        }}><ChevronLeft size={16} /></button>
        <button aria-label="Next alert page" title="Next alert page" disabled={!last || records.length <= alertPageSize || pending} onClick={() => {
          if (!last) return;
          setPending(true); setCursors((current) => [...current, last.seq]);
        }}><ChevronRight size={16} /></button>
      </div>
      {initialAlertId && <DetailDrawer key={initialAlertId} snap={snap} runId={runId} archived={archived}
        alertId={initialAlertId} selected={records.find((alert) => alert.id === initialAlertId)} open={open} close={() => {
        onCloseAlert();
        opener.current?.focus();
      }} />}
    </section>
  );
}

type AuditRow = EventRow & { run: number };
const pageSize = 50;

export function RecordExplorer({ kind, snap, runId, open }: {
  kind: "telemetry" | "audit"; snap: Snap; runId: number; open: OpenIncident;
}) {
  const audit = kind === "audit";
  const [cursors, setCursors] = useState([0]);
  const [device, setDevice] = useState("");
  const [flagged, setFlagged] = useState("");
  const [action, setAction] = useState("");
  const [incidentId, setIncidentId] = useState("");
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<(AuditRow | Sample)[]>([]);
  const [pending, setPending] = useState(true);
  const [failure, setFailure] = useState("");
  const [reload, setReload] = useState(0);
  const after = cursors.at(-1) ?? 0;

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ run: String(runId), after: String(after), limit: String(pageSize + 1) });
    if (query.trim()) params.set("q", query.trim());
    if (audit) {
      if (action.trim()) params.set("event", action.trim().toLowerCase().replace(/\s+/g, "_"));
      if (incidentId.trim()) params.set("incident_id", incidentId.trim());
    } else {
      if (device) params.set("device", device);
      if (flagged) params.set("flagged", flagged);
    }
    read<(AuditRow | Sample)[]>(kind + "?" + params, controller.signal).then((value) => {
      if (!controller.signal.aborted) {
        setRows(value);
        setFailure("");
        setPending(false);
      }
    }).catch((error) => {
      if (!controller.signal.aborted) {
        setFailure(String(error));
        setPending(false);
      }
    });
    return () => controller.abort();
  }, [action, after, audit, device, flagged, incidentId, kind, query, reload, runId]);

  const pageRows = rows.slice(0, pageSize);
  const last = pageRows.at(-1);
  const columns = audit ? 6 : 8;
  const searchLabel = audit ? "Search audit history" : "Search telemetry";
  const hasFilters = Boolean(query.trim() || device || flagged || action.trim() || incidentId.trim());
  const filtersChanged = () => {
    setCursors([0]);
    setPending(true);
  };

  return (
    <section className="panel data-panel">
      <div className="data-panel-heading"><div>
        <h2>{audit ? "Recorded activity" : "Synthetic telemetry windows"}</h2>
        <p>{audit ? "The audit stores simulator and case transitions. Historical records can lack action times or actor attribution." : "Each row is one stored simulator observation."}</p>
      </div><button onClick={() => { setPending(true); setReload((value) => value + 1); }}>Refresh</button></div>
      <div className="data-toolbar">
        <label className="soc-search"><Search size={15} aria-hidden="true" /><input type="search" aria-label={searchLabel}
          placeholder={searchLabel} value={query} maxLength={120} onChange={(event) => { setQuery(event.target.value); filtersChanged(); }} /></label>
        {audit ? <>
          <label className="soc-filter">Action<input type="search" placeholder="Exact action" value={action}
            maxLength={64} onChange={(event) => { setAction(event.target.value); filtersChanged(); }} /></label>
          <label className="soc-filter">Incident ID<input type="search" placeholder="Exact incident ID" value={incidentId}
            maxLength={64} onChange={(event) => { setIncidentId(event.target.value); filtersChanged(); }} /></label>
        </> : <>
          <label className="soc-filter">Device<select value={device} onChange={(event) => { setDevice(event.target.value); filtersChanged(); }}>
            <option value="">All devices</option>{snap.devices.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
          </select></label>
          <label className="soc-filter">Detection<select value={flagged} onChange={(event) => { setFlagged(event.target.value); filtersChanged(); }}>
            <option value="">All windows</option><option value="true">Flagged</option><option value="false">Clear</option>
          </select></label>
        </>}
      </div>
      <div className="soc-table-scroll" tabIndex={0} aria-busy={pending} aria-label={audit ? "Recorded audit activity" : "Recorded telemetry windows"}>
        <table>
          <thead><tr>{(audit ? ["Sequence", "Action", "Incident", "Actor", "Recorded action time", "Details"]
            : ["Sample", "Device", "Simulated event time", "Telemetry receipt time", "Protocol", "Packets/s", "Detection", "Replay source"]).map((label) => <th key={label}>{label}</th>)}</tr></thead>
          <tbody>{pending ? <EmptyRows columns={columns}>Loading records…</EmptyRows>
            : failure ? <EmptyRows columns={columns}><span role="alert">{failure}</span></EmptyRows>
            : pageRows.length === 0 ? <EmptyRows columns={columns}>{hasFilters ? "No records in this run match your filters." : "No records are available for this run."}</EmptyRows>
            : pageRows.map((row) => "seq" in row ? (
              <tr key={row.seq}>
                <td className="record-id">{row.seq}</td><td>{title(row.event)}<small className="cell-detail">Simulated tick {row.tick ?? "Unavailable"}</small></td>
                <td>{row.incident ? <LinkButton onClick={() => open(row.incident!, row.run)}>{row.incident}</LinkButton> : "—"}</td>
                <td>{typeof row.details.actor === "string" ? row.details.actor : "Unavailable"}{typeof row.details.role === "string" && <small className="cell-detail">{title(row.details.role)}</small>}</td>
                <td><Timestamp value={row.occurred_at} /></td>
                <td><details><summary>Inspect record</summary><pre>{JSON.stringify(row.details, null, 2)}</pre></details></td>
              </tr>
            ) : (
              <tr key={row.id}>
                <td className="record-id">{row.id}</td><td>{assetName(snap, row.device)}</td>
                <td><Timestamp value={row.time} /></td><td><Timestamp value={row.received_at} /></td>
                <td>{row.protocol}</td><td>{row.packets_s}</td><td>{row.flagged ? <Badge value="flagged" /> : "Clear"}</td>
                <td>{row.replayed_from ?? "—"}</td>
              </tr>
            ))}</tbody>
        </table>
      </div>
      <div className="data-pagination">
        <span>{pending || failure ? `Page ${cursors.length}` : `${pageRows.length} shown on page ${cursors.length}`}</span>
        <button aria-label="Previous page" title="Previous page" disabled={cursors.length < 2 || pending} onClick={() => {
          setPending(true); setCursors((current) => current.slice(0, -1));
        }}><ChevronLeft size={16} /></button>
        <button aria-label="Next page" title="Next page" disabled={rows.length <= pageSize || !last || pending || Boolean(failure)} onClick={() => {
          if (!last) return;
          setPending(true); setCursors((current) => [...current, "seq" in last ? last.seq : last.id]);
        }}><ChevronRight size={16} /></button>
      </div>
    </section>
  );
}

export function AssetInventory({ snap, onSelect }: { snap: Snap; onSelect: (id: string) => void }) {
  return (
      <section className="panel data-panel">
        <div className="data-panel-heading"><h2>Device inventory · {snap.devices.length}</h2></div>
        <div className="soc-table-scroll" tabIndex={0} aria-label="Device inventory table"><table>
          <thead><tr><th>Device</th><th>Category</th><th>Criticality</th><th>Simulated capacity</th><th>Active controls</th></tr></thead>
          <tbody>{snap.devices.map((device) => <tr key={device.id}>
            <td><LinkButton onClick={() => onSelect(device.id)}>{device.name}</LinkButton><small className="cell-detail">{device.id}</small></td><td>{device.category}</td>
            <td>{device.critical ? "Critical" : "Standard"}</td><td>{pct(device.condition)}</td>
            <td>{device.policies.length ? device.policies.map(title).join(", ") : "None"}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
  );
}

export function ActionCenter({ snap, analystMode, open, plan, recover }: {
  snap: Snap; analystMode: boolean; open: (id: string) => void;
  plan: (id: string) => void; recover: (id: string) => void;
}) {
  const rows = snap.incidents.filter((row) => row.lease_active || row.verification || row.temporal_verification ||
    row.rollback_verification || row.recovery_verification || row.state === "human_review" || row.case?.status === "escalated");
  return (
    <section className="panel data-panel">
      <div className="data-panel-heading"><div><h2>Response activity</h2><p>{analystMode
        ? "Review case escalations and response readbacks. Approval stays with the authorized case owner."
        : "Review current-run simulator outcomes, including automatically applied temporary controls."}</p></div></div>
      <div className="soc-table-scroll" tabIndex={0} aria-label="Response activity table"><table>
        <thead><tr><th>Incident</th><th>Asset</th><th>Owner</th><th>Response state</th><th>Temporary control</th><th>Recorded readback</th><th>Open</th></tr></thead>
        <tbody>{rows.length ? rows.map((row) => {
          const results = row.recovery_verification ? (row.recovery_verification.safe ? "Recovery readback passed" : "Recovery readback failed")
            : row.rollback_verification ? (row.rollback_verification.safe ? "Rollback readback passed" : "Rollback readback flagged")
            : row.temporal_verification ? (row.temporal_verification.prediction_disagreement ? "Forecast disagreement" : row.temporal_verification.verified ? "Joint verification passed" : "Joint verification failed")
            : row.verification ? (row.verification.safe ? "Service check passed" : "Service check flagged") : "Awaiting review";
          return <tr key={row.id}><td><LinkButton onClick={() => open(row.id)}>{signalName(row)}</LinkButton><small className="cell-detail">{row.id}</small></td>
            <td>{assetName(snap, row.device)}</td><td>{row.case?.assignee ?? (analystMode ? "Unassigned" : "—")}</td>
            <td><Badge value={row.state} /></td>
            <td><span title="A temporary control changes simulator state until the incident's policy lease is released">{row.lease_active ? title(row.policy) : "None active"}</span></td><td>{results}</td>
            <td><div className="row-actions"><LinkButton onClick={() => plan(row.id)}>Horizon</LinkButton><LinkButton onClick={() => recover(row.id)}>Recovery</LinkButton></div></td></tr>;
        }) : <EmptyRows columns={7}>No reviews, controls or response outcomes in this run.</EmptyRows>}</tbody>
      </table></div>
    </section>
  );
}

export function SessionSettings({ session, theme, setTheme }: {
  session: Session | null; theme: "light" | "dark"; setTheme: (theme: "light" | "dark") => void;
}) {
  return <div className="settings-grid">
    <section className="panel"><h2>Session</h2>
      {session ? <>
        <dl className="soc-facts">
          <div><dt>Mode</dt><dd>{session.mode === "analyst" ? "Analyst workflow" : "Simulation"}</dd></div>
          <div><dt>Signed-in actor</dt><dd>{session.actor?.username ?? "No named analyst session"}</dd></div>
          <div><dt>Role</dt><dd>{session.actor ? title(session.actor.role) : "Unavailable"}</dd></div>
          <div><dt>Environment</dt><dd>Local synthetic campus</dd></div>
        </dl>
        <p>Analyst and lead accounts are configured when the local service starts.</p>
      </> : <p>Loading session…</p>}
    </section>
    <section className="panel"><h2>Appearance</h2><p>Theme preferences are saved in this browser.</p>
      <label className="soc-filter">Theme <select value={theme} onChange={(event) => setTheme(event.target.value === "dark" ? "dark" : "light")}><option value="light">Light</option><option value="dark">Dark</option></select></label>
    </section>
  </div>;
}
