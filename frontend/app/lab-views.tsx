"use client";

import { Fragment, useEffect, useState } from "react";
import {
  Activity,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  Layers3,
  Play,
  RotateCcw,
  Search,
  ShieldCheck,
} from "lucide-react";
import {
  AnalystActor,
  Book,
  CommandResult,
  EventRow,
  Incident,
  Snap,
  pct,
  read,
  title,
  utcTimestamp,
} from "./types";
import "./lab-views.css";

type SharedProps = {
  snap: Snap;
  incident?: Incident;
  analystMode?: boolean;
  actor?: AnalystActor | null;
  select: (id: string) => void;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
};

type Mark = "stack" | "play" | "scope" | "check" | "shield" | "history";

function MarkIcon({ kind }: { kind: Mark }) {
  const Icon = {
    stack: Layers3,
    play: Play,
    scope: Activity,
    check: CheckCircle2,
    shield: ShieldCheck,
    history: RotateCcw,
  }[kind];
  return (
    <span aria-hidden="true" className={"lv-mark lv-mark-" + kind}>
      <Icon size={20} strokeWidth={1.65} />
    </span>
  );
}

function IncidentPicker({
  snap,
  incident,
  select,
}: Pick<SharedProps, "snap" | "incident" | "select">) {
  return (
    <label>
      Incident
      <select
        value={incident?.id ?? ""}
        onChange={(e) => select(e.target.value)}
      >
        {snap.incidents.map((row) => (
          <option value={row.id} key={row.id}>
            {row.id} · {row.device} · {title(row.state)}
          </option>
        ))}
      </select>
    </label>
  );
}

function stat(label: string, value: number | string, mark: Mark) {
  return (
    <div className="lv-stat">
      <MarkIcon kind={mark} />
      <div>
        <strong>{value}</strong>
        <span>{label}</span>
      </div>
    </div>
  );
}

export function PlaybookCatalog({
  books,
  snap,
  incident,
  events,
  analystMode = false,
  actor = null,
  select,
  busy,
  command,
}: SharedProps & { books: Book[]; events: EventRow[] }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [expanded, expand] = useState("");
  const [remediationEvidence, setRemediationEvidence] = useState("synthetic_cleanup");
  const used = new Set(snap.incidents.map((row) => row.playbook));
  const active = snap.incidents.filter((row) => row.lease_active);
  const probes = snap.incidents.flatMap((row) =>
    row.verification ? [row.verification] : [],
  );
  const verified = probes.filter((row) => row.contained && row.safe).length;
  const visible = books.filter(
    (book) =>
      (filter === "all" || used.has(book.id)) &&
      (book.name + " " + book.trigger)
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const canRelease = Boolean(
    incident?.lease_active &&
    ["contained", "human_review"].includes(incident.state) &&
    (!analystMode || (actor && incident.case?.assignee === actor.username)),
  );
  return (
    <div className="lv">
      <div className="lv-stats">
        {stat("Total playbooks", books.length, "stack")}
        {stat("Active controls", active.length, "play")}
        {stat(
          "Latest probes passed",
          verified + " / " + probes.length,
          "check",
        )}
        {stat(
          "Human review",
          snap.incidents.filter((row) => row.state === "human_review").length,
          "history",
        )}
      </div>
      <div className="lv-tools">
        <div className="lv-tabs" aria-label="Playbook filter">
          <button
            type="button"
            aria-pressed={filter === "all"}
            onClick={() => setFilter("all")}
          >
            All playbooks
          </button>
          <button
            type="button"
            aria-pressed={filter === "used"}
            onClick={() => setFilter("used")}
          >
            Used this run ({used.size})
          </button>
        </div>
        <div className="lv-search">
          <Search aria-hidden="true" size={16} />
          <input
            aria-label="Search playbooks"
            type="search"
            placeholder="Search playbooks…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>
      <section className="lv-card lv-table-card" aria-label="Playbook catalog">
        <div className="lv-scroll">
          <table className="lv-catalog">
            <thead>
              <tr>
                <th>Playbook</th>
                <th>Trigger condition</th>
                <th>Verification</th>
                <th>Rollback</th>
                <th>Latest incident</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((book) => {
                const matches = snap.incidents.filter(
                  (row) => row.playbook === book.id,
                );
                const latest = matches.sort(
                  (a, b) => b.last_sample - a.last_sample,
                )[0];
                const hasLease = matches.some((row) => row.lease_active);
                return (
                  <Fragment key={book.id}>
                    <tr>
                      <td>
                        <button
                          type="button"
                          className="lv-book"
                          aria-expanded={expanded === book.id}
                          onClick={() =>
                            expand(expanded === book.id ? "" : book.id)
                          }
                        >
                          <MarkIcon
                            kind={
                              book.id === "critical_containment" ||
                              book.id === "quarantine"
                                ? "shield"
                                : "scope"
                            }
                          />
                          <span>{book.name}</span>
                          <ChevronDown
                            className="lv-disclosure"
                            aria-hidden="true"
                            size={14}
                          />
                        </button>
                      </td>
                      <td>{book.trigger}</td>
                      <td>
                        <ul className="lv-checklist">
                          <li>
                            <Check aria-hidden="true" size={13} />
                            Residual risk ≤ 0.85
                          </li>
                          <li>
                            <Check aria-hidden="true" size={13} />
                            Service floors met
                          </li>
                        </ul>
                      </td>
                      <td>
                        {hasLease ? (
                          <span className="lv-pill lv-good">Available</span>
                        ) : (
                          <span className="lv-muted">No active lease</span>
                        )}
                      </td>
                      <td>
                        {latest ? (
                          <button
                            className="lv-record"
                            type="button"
                            onClick={() => {
                              select(latest.id);
                              document
                                .getElementById("playbook-history")
                                ?.scrollIntoView({ block: "start" });
                            }}
                          >
                            {latest.id}
                            <span>{title(latest.state)}</span>
                          </button>
                        ) : (
                          <span className="lv-muted">No incidents</span>
                        )}
                      </td>
                    </tr>
                    {expanded === book.id && (
                      <tr>
                        <td colSpan={5} className="lv-contract">
                          <div>
                            <section>
                              <h3>Preconditions</h3>
                              <ul>
                                {book.preconditions.map((p) => (
                                  <li key={p}>{p}</li>
                                ))}
                              </ul>
                            </section>
                            <section>
                              <h3>Execution steps</h3>
                              <ol>
                                {book.steps.map((p) => (
                                  <li key={p}>{p}</li>
                                ))}
                              </ol>
                            </section>
                            <section>
                              <h3>Failure and recovery</h3>
                              <p>
                                {book.failure}. {book.rollback}. {book.recovery}
                                .
                              </p>
                            </section>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
          {!visible.length && (
            <p className="lv-empty">No playbooks match this view.</p>
          )}
        </div>
      </section>
      {incident && (
        <section className="lv-card" id="playbook-history">
          <div className="lv-heading">
            <h2>Execution history</h2>
            <div className="lv-inline">
              <button
                disabled={busy || !canRelease}
                onClick={() =>
                  command("incidents/" + incident.id + "/rollback")
                }
              >
                Roll back
              </button>
              <button
                disabled={busy || !canRelease}
                onClick={() => command("incidents/" + incident.id + "/recover")}
              >
                Recover
              </button>
            </div>
          </div>
          <IncidentPicker snap={snap} incident={incident} select={select} />
          <div className="lv-remediation">
            <label>
              Simulated remediation evidence
              <select value={remediationEvidence} onChange={(e) => setRemediationEvidence(e.target.value)}>
                <option value="synthetic_cleanup">Synthetic cleanup completed</option>
                <option value="credential_rotation">Credential rotation completed</option>
                <option value="firmware_restored">Firmware restored</option>
              </select>
            </label>
            <button
              disabled={busy || !canRelease}
              onClick={() => command("incidents/" + incident.id + "/remediate", { evidence: remediationEvidence })}
            >
              Record simulated remediation
            </button>
            <small>Recovery then needs three fresh clean samples spanning at least ten simulated seconds.</small>
          </div>
          <ol className="lv-events">
            {events
              .filter((event) => event.incident === incident.id)
              .map((event) => (
                <li key={event.seq}>
                  <small>
                    {analystMode ? <>Recorded action time {utcTimestamp(event.occurred_at)} · </> : null}
                    Window {event.tick}
                  </small>
                  <div>
                    <strong>{title(event.event)}</strong>
                    {!!Object.keys(event.details).length && (
                      <details>
                        <summary>Evidence</summary>
                        <pre>{JSON.stringify(event.details, null, 2)}</pre>
                      </details>
                    )}
                  </div>
                </li>
              ))}
          </ol>
        </section>
      )}
    </div>
  );
}

const presets = [
  {
    device: "sensor",
    scenario: "unexpected",
    name: "Unexpected peers",
    target: "Monitoring sensor",
  },
  {
    device: "camera",
    scenario: "surge",
    name: "Traffic surge",
    target: "CCTV camera",
  },
  {
    device: "sensor",
    scenario: "integrity",
    name: "Heartbeat integrity fault",
    target: "Monitoring sensor",
  },
  {
    device: "temp",
    scenario: "integrity",
    name: "Device quarantine",
    target: "Room thermometer",
  },
];

type ArenaStrategy = {
  cases: number;
  threat_cases: number;
  threat_containment_rate: number;
  case_detection_recall: number;
  false_positive_cases: number;
  mean_weighted_availability_60s: number;
  service_floor_violation_replicates: number;
  human_review_cases: number;
  rollback_success_rate: number | null;
  mean_response_latency_ms: number;
  prediction_disagreement_cases: number;
};
type ArenaCase = {
  scenario_id: string;
  family: string;
  seed: number;
  expected: string;
  detected_incidents: number;
  elapsed_ms: number;
  scenario_sha256: string;
  detection: { index: number; device: string; truth: boolean; flagged: boolean; score: number }[];
  strategies: Record<string, {
    proposed_actions: Record<string, string>;
    human_review_required: boolean;
    verification: { passed: boolean; rollback_performed: boolean; rollback_restored_baseline: boolean };
    failures: string[];
  }>;
};
type ArenaResult = {
  suite: string;
  seed: number;
  completed_scenarios: number;
  requested_scenarios: number;
  failure_count: number;
  runtime_model_warmup_ms: number;
  manifest_sha256: string;
  response_comparison: Record<string, ArenaStrategy>;
  cases: ArenaCase[];
  runner_failures: { scenario_id: string; family: string; error: string }[];
};
type ArenaJob = {
  id: string;
  suite: string;
  seed: number;
  status: "queued" | "running" | "complete" | "cancelled" | "failed" | "interrupted";
  progress: number;
  total: number;
  count: number;
  families: string[];
  retry_of?: string | null;
  current_family?: string | null;
  result?: ArenaResult | null;
  error?: string | null;
};
type ArenaJobSummary = Omit<ArenaJob, "result">;
type ArenaJobLookup = { requestedId?: string; job: ArenaJob | null; error?: string };

type ArenaCatalog = {
  families: { id: string; description: string }[];
  quick_default_count: number; comprehensive_default_count: number; maximum_count: number;
};

function arenaJobLabel(status: ArenaJob["status"]) {
  return status.charAt(0).toUpperCase() + status.slice(1);
}

function arenaJobActive(status?: ArenaJob["status"]) {
  return status === "queued" || status === "running";
}

export function Crucible({ jobId, onSelectJob }: { jobId?: string; onSelectJob: (id: string) => void }) {
  const [lookup, setLookup] = useState<ArenaJobLookup | null>(null);
  const [savedJobs, setSavedJobs] = useState<ArenaJobSummary[]>([]);
  const [historyError, setHistoryError] = useState("");
  const [catalog, setCatalog] = useState<ArenaCatalog | null>(null);
  const [catalogOpen, setCatalogOpen] = useState(true);
  const [families, setFamilies] = useState<string[]>([]);
  const [count, setCount] = useState("");
  const [catalogError, setCatalogError] = useState("");
  const [failedOnly, setFailedOnly] = useState(true);
  const [page, setPage] = useState(0);
  const [suite, setSuite] = useState<"quick" | "comprehensive">("quick");
  const [seed, setSeed] = useState("2027");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState("");
  const selection = lookup?.requestedId === jobId ? lookup : null;
  const job = selection?.job;
  const selectedId = job?.id;
  const selectedStatus = job?.status;
  useEffect(() => {
    const controller = new AbortController();
    read<ArenaCatalog>("arena/families", controller.signal).then(setCatalog)
      .catch((reason) => { if (!controller.signal.aborted) setCatalogError(String(reason)); });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const id = jobId ? encodeURIComponent(jobId) : "latest";
    fetch("/api/arena/jobs/" + id, { cache: "no-store", signal: controller.signal })
      .then(async (response) => {
        if (response.status === 404 && !jobId) return null;
        if (response.status === 404) throw Error("This Crucible run is unavailable.");
        if (!response.ok) throw Error("Could not load the Crucible run.");
        return (await response.json()) as ArenaJob;
      })
      .then((saved) => {
        if (controller.signal.aborted) return;
        setLookup({ requestedId: jobId, job: saved });
        setPage(0);
        setExpanded("");
        if (saved) setCatalogOpen(false);
      })
      .catch((reason) => {
        if (!controller.signal.aborted) setLookup({ requestedId: jobId, job: null, error: String(reason) });
      });
    return () => controller.abort();
  }, [jobId]);
  useEffect(() => {
    const controller = new AbortController();
    read<ArenaJobSummary[]>("arena/jobs", controller.signal).then((saved) => {
      if (controller.signal.aborted) return;
      setSavedJobs(saved);
      setHistoryError("");
    }).catch((reason) => { if (!controller.signal.aborted) setHistoryError(String(reason)); });
    return () => controller.abort();
  }, [selectedId, selectedStatus]);
  useEffect(() => {
    if (!selectedId || !arenaJobActive(selectedStatus)) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const poll = async () => {
      try {
        const next = await read<ArenaJob>("arena/jobs/" + encodeURIComponent(selectedId), controller.signal);
        if (controller.signal.aborted) return;
        setLookup((current) => current?.requestedId === jobId && current?.job?.id === selectedId &&
          arenaJobActive(current.job.status) ? { requestedId: jobId, job: next } : current);
        setError("");
        if (!arenaJobActive(next.status)) return;
      } catch (reason) {
        if (controller.signal.aborted) return;
        setError(String(reason));
      }
      timer = window.setTimeout(poll, 900);
    };
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [jobId, selectedId, selectedStatus]);
  async function startJob(path: string, body?: object) {
    setWorking(true);
    setError("");
    try {
      const response = await fetch("/api/arena/jobs" + path, {
        method: "POST",
        ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
      });
      const data = (await response.json()) as ArenaJob & { detail?: unknown };
      if (!response.ok)
        throw Error(typeof data.detail === "string" ? data.detail : "Could not start the Crucible run.");
      setLookup({ requestedId: data.id, job: data });
      setCatalogOpen(false);
      setExpanded("");
      setPage(0);
      onSelectJob(data.id);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setWorking(false);
    }
  }
  async function cancel() {
    if (!job) return;
    try {
      const response = await fetch("/api/arena/jobs/" + encodeURIComponent(job.id) + "/cancel", { method: "POST" });
      if (!response.ok) throw Error("Could not cancel Arena suite");
      const next = (await response.json()) as ArenaJob;
      setLookup((current) => current?.job?.id === job.id && arenaJobActive(current.job.status) ? { ...current, job: next } : current);
    } catch (reason) {
      setError(String(reason));
    }
  }
  async function download(format: "json" | "csv") {
    if (!job) return;
    try {
      const response = await fetch("/api/arena/jobs/" + encodeURIComponent(job.id) + "/export?format=" + format);
      if (!response.ok) throw Error("Could not export Arena report");
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "o3-arena-" + job.id + "." + format;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(String(reason));
    }
  }
  const report = job?.result;
  const issues = report?.cases.filter((scenario) =>
    Object.values(scenario.strategies).some((strategy) => strategy.failures.length),
  ) ?? [];
  const names: Record<string, string> = {
    fixed_rule: "Fixed rule",
    criticality_aware: "Criticality-aware",
    o3_deterministic: "O3 deterministic",
    o3_foresight_joint: "Horizon joint planner",
  };
  const activeJob = arenaJobActive(job?.status);
  const availableJobs = job && !savedJobs.some(({ id }) => id === job.id) ? [job, ...savedJobs] : savedJobs;
  const replay = (scenarioId: string) => {
    if (job) void startJob("/" + encodeURIComponent(job.id) + "/replay", { scenario_id: scenarioId });
  };
  const defaultCount = suite === "quick" ? catalog?.quick_default_count : catalog?.comprehensive_default_count;
  const invalidCount = count !== "" && (!Number.isInteger(Number(count)) || Number(count) < 1 || Number(count) > (catalog?.maximum_count ?? 1000));
  const validSeed = seed !== "" && Number.isInteger(Number(seed)) && Number(seed) >= 0 && Number(seed) <= 2147483647;
  const cases = failedOnly ? issues : report?.cases ?? [];
  return (
    <div className="lv crucible">
    <section className="lv-card arena-panel" aria-label="Crucible synthetic evaluation">
      <div className="lv-heading">
        <div>
          <h2>Run configuration</h2>
          <p>Compare defensive policies against the same seeded synthetic cases in an isolated test database.</p>
        </div>
        {job && <span className="lv-pill">{job.status === "interrupted" ? "Interrupted" : job.status}</span>}
      </div>
      <div className="cr-history">
        <label className="soc-filter">Saved run
          <select value={jobId ?? ""} onChange={(event) => {
            setError("");
            onSelectJob(event.target.value);
          }} disabled={working}>
            <option value="">Latest run</option>
            {availableJobs.map((saved) => <option key={saved.id} value={saved.id}>
              {saved.id} · {arenaJobLabel(saved.status)} · seed {saved.seed}
            </option>)}
            {jobId && !availableJobs.some(({ id }) => id === jobId) && <option value={jobId}>{jobId}</option>}
          </select>
        </label>
        {historyError && <p className="foresight-error" role="alert">{historyError}</p>}
        {job && <dl className="cr-run-details">
          <div><dt>Run ID</dt><dd><a className="link" href={"#crucible?" + new URLSearchParams({ job: job.id })}>{job.id}</a></dd></div>
          <div><dt>Saved settings</dt><dd>{title(job.suite)} · seed {job.seed} · {job.count} cases</dd></div>
          {job.retry_of && <div><dt>Retry of</dt><dd>
            <a className="link" href={"#crucible?" + new URLSearchParams({ job: job.retry_of })}>{job.retry_of}</a>
          </dd></div>}
          <div className="cr-run-families"><dt>Scenario families</dt><dd>{job.families.map(title).join(", ") || "Unavailable"}</dd></div>
        </dl>}
      </div>
      <div className="arena-controls">
        <label>
          Suite
          <select value={suite} onChange={(event) => setSuite(event.target.value as "quick" | "comprehensive")}>
            <option value="quick">Quick suite</option>
            <option value="comprehensive">Comprehensive suite</option>
          </select>
        </label>
        <label>
          Seed
          <input type="number" min="0" max="2147483647" value={seed} onChange={(event) => setSeed(event.target.value)} />
        </label>
        <label>
          Case count
          <input type="number" min={1} max={catalog?.maximum_count ?? 1000} value={count} placeholder={defaultCount?.toString()} onChange={(e) => setCount(e.target.value)} />
        </label>
        <button className="primary" disabled={!selection || activeJob || working || !validSeed || invalidCount} onClick={() => void startJob("", {
          suite, seed: Number(seed),
          ...(count !== "" && { count: Number(count) }),
          ...(families.length > 0 && { families }),
        })}>
          {working ? "Starting…" : "Run suite"}
        </button>
        {activeJob && <button onClick={() => void cancel()}>Cancel run</button>}
      </div>
      <details className="cr-family" open={catalogOpen} onToggle={(event) => setCatalogOpen(event.currentTarget.open)}>
        <summary>Scenario catalog {catalog ? `(${catalog.families.length})` : ""}{families.length > 0 ? ` · ${families.length} selected` : ""}</summary>
        <p>Leave the selection empty to use the suite defaults.</p>
        {catalogError && <p role="alert">{catalogError}</p>}
        {!catalog && !catalogError && <p role="status">Loading the scenario catalog…</p>}
        <div className="cr-family-list">
          {catalog?.families.map((family) => <label key={family.id}>
            <input type="checkbox" checked={families.includes(family.id)} onChange={(e) => {
              const checked = e.target.checked;
              setFamilies((old) => checked ? [...old, family.id] : old.filter((id) => id !== family.id));
            }} />
            <span><strong>{title(family.id)}</strong><small>{family.description}</small></span>
          </label>)}
        </div>
      </details>
      {job && (activeJob || job.status === "interrupted") && (
        <div className="arena-progress" role="status">
          <progress aria-label="Completed cases" value={job.progress} max={job.total || 1} />
          <span>{job.progress} / {job.total} · {job.current_family ?? (activeJob ? "Starting" : "Interrupted")}</span>
        </div>
      )}
      {job?.status === "interrupted" && <div className="cr-interrupted">
        <p>The server restarted before this attempt finished. Retry with its saved settings to create a new run.</p>
        <button disabled={working} onClick={() => void startJob("/" + encodeURIComponent(job.id) + "/retry")}>
          Retry interrupted run
        </button>
      </div>}
      {error && <p className="foresight-error" role="alert">{error}</p>}
      {selection?.error && <p className="foresight-error" role="alert">{selection.error}</p>}
      {job?.status === "failed" && <p className="foresight-error">{job.error}</p>}
      {!job && !error && !selection?.error && <p className="cr-empty" role="status">{selection ? "No saved Crucible runs. Run a suite to see measured outcomes." : "Loading the Crucible run…"}</p>}
      {report && (
        <>
          <h2 className="cr-result-heading">Run results</h2>
          <div className="arena-report-head">
            <span>{report.completed_scenarios} / {report.requested_scenarios} cases · seed {report.seed}</span>
            <span>{report.failure_count} reported failures · model warm-up {report.runtime_model_warmup_ms.toFixed(0)} ms</span>
            <div>
              <button onClick={() => void download("json")}>Export JSON</button>
              <button onClick={() => void download("csv")}>Export CSV</button>
            </div>
          </div>
          <h3>Policy comparison</h3>
          <div className="lv-scroll" role="region" aria-label="Policy results" tabIndex={0}>
            <table className="arena-table">
              <thead>
                <tr>
                  <th>Response method</th>
                  <th>Threat containment</th>
                  <th>Detection recall</th>
                  <th>False-positive cases</th>
                  <th>Service availability</th>
                  <th>Floor breach replicates</th>
                  <th>Reviews</th>
                  <th>Rollback success</th>
                  <th>Decision ms</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(report.response_comparison).map(([method, values]) => (
                  <tr key={method}>
                    <th scope="row">{names[method] ?? title(method)}</th>
                    <td>{values.threat_cases ? pct(values.threat_containment_rate) : "No threat cases"}</td>
                    <td>{values.threat_cases ? pct(values.case_detection_recall) : "No threat cases"}</td>
                    <td>{values.false_positive_cases}</td>
                    <td>{values.cases ? pct(values.mean_weighted_availability_60s) : "—"}</td>
                    <td>{values.service_floor_violation_replicates}</td>
                    <td>{values.human_review_cases}</td>
                    <td>{values.rollback_success_rate == null ? "—" : pct(values.rollback_success_rate)}</td>
                    <td>{values.cases ? values.mean_response_latency_ms.toFixed(2) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="arena-summary-note">
            <span>Seed manifest · {report.manifest_sha256.slice(0, 20)}…</span>
            <span>{title(report.suite)} suite · {job?.id}</span>
          </div>
          <details className="arena-failures">
            <summary>Scenario outcomes and replay · {issues.length + report.runner_failures.length} cases with failures</summary>
            <label className="cr-filter"><input type="checkbox" checked={failedOnly} onChange={(e) => { setFailedOnly(e.target.checked); setPage(0); }} /> Show failed scenarios only</label>
            {report.runner_failures.map((failure) => (
              <div className="arena-case" key={failure.scenario_id}>
                <strong>{failure.scenario_id} · {title(failure.family)}</strong>
                <span>{failure.error}</span>
                <button disabled={working || activeJob} onClick={() => replay(failure.scenario_id)}>Replay exact seed</button>
              </div>
            ))}
            {cases.slice(page * 20, (page + 1) * 20).map((scenario) => {
              const categories = [...new Set(Object.values(scenario.strategies).flatMap((strategy) => strategy.failures))];
              return (
                <article className="arena-case" key={scenario.scenario_id}>
                  <div className="arena-case-head">
                    <button aria-expanded={expanded === scenario.scenario_id} onClick={() => setExpanded(expanded === scenario.scenario_id ? "" : scenario.scenario_id)}>
                      {scenario.scenario_id} · {title(scenario.family)}
                    </button>
                    <button disabled={working || activeJob} onClick={() => replay(scenario.scenario_id)}>Replay exact seed</button>
                  </div>
                  <div className="cr-case-outcome"><span><small>Expected</small>{scenario.expected}</span><span><small>Observed</small>{scenario.detected_incidents} detected incidents · {scenario.detection.filter((row) => row.flagged).length}/{scenario.detection.length} windows flagged</span></div>
                  <small>{categories.length ? categories.map(title).join(" · ") : "No recorded policy failures"} · seed {scenario.seed}</small>
                  {expanded === scenario.scenario_id && (
                    <div className="lv-scroll" role="region" aria-label="Observed outcomes by policy" tabIndex={0}><table>
                      <thead><tr><th>Policy</th><th>Proposed controls</th><th>Verification</th><th>Rollback</th><th>Review</th></tr></thead>
                      <tbody>{Object.entries(scenario.strategies).map(([key, strategy]) => <tr key={key}>
                        <th scope="row">{names[key] ?? title(key)}</th>
                        <td>{Object.entries(strategy.proposed_actions).map(([device, action]) => `${device} · ${title(action)}`).join(", ") || "None"}</td>
                        <td>{strategy.verification.passed ? "Passed" : "Failed"}</td>
                        <td>{strategy.verification.rollback_performed ? (strategy.verification.rollback_restored_baseline ? "Restored" : "Unconfirmed") : "None"}</td>
                        <td>{strategy.human_review_required ? "Required" : "None"}</td>
                      </tr>)}</tbody>
                    </table><small>Scenario SHA-256 · {scenario.scenario_sha256}</small></div>
                  )}
                </article>
              );
            })}
            {cases.length > 20 && <div className="arena-controls">
              <button disabled={!page} onClick={() => setPage(page - 1)}>Previous</button>
              <span>Page {page + 1} of {Math.ceil(cases.length / 20)}</span>
              <button disabled={(page + 1) * 20 >= cases.length} onClick={() => setPage(page + 1)}>Next</button>
            </div>}
            {cases.length === 0 && !report.runner_failures.length && <p>No scenarios match this filter.</p>}
          </details>
        </>
      )}
    </section>
    </div>
  );
}

export function SimulationLab({
  snap,
  options,
  incident,
  analystMode = false,
  actor = null,
  select,
  busy,
  command,
  investigate,
}: SharedProps & {
  options: { devices: string[]; scenarios: string[] };
  investigate: (id: string) => void;
}) {
  const [device, setDevice] = useState("sensor");
  const [scenario, setScenario] = useState("unexpected");
  const [capacity, setCapacity] = useState("1");
  const [seed, setSeed] = useState(String(snap.run.seed));
  const [scenarioResult, setScenarioResult] = useState<{
    sample: number;
    device: string;
    incident: Incident | null;
  }>();
  const lastSample = snap.telemetry[0];
  const workflowDevice = scenarioResult?.device ?? lastSample?.device;
  const workflowSample = scenarioResult?.sample ?? lastSample?.id;
  const latest = scenarioResult
    ? (analystMode && snap.incidents.find((row) => row.id === scenarioResult.incident?.id)) || scenarioResult.incident
    : snap.incidents.find((row) => row.last_sample === lastSample?.id);
  const probe =
    latest?.recovery_verification ??
    latest?.rollback_verification ??
    latest?.verification;
  const recentEvents = latest
    ? snap.audit
        .filter((event) => event.incident === latest.id)
        .slice(0, 7)
        .reverse()
    : [];
  const deviceInfo = snap.devices.find((row) => row.id === device);
  const numericSeed = Number(seed);
  const numericCapacity = Number(capacity);
  const mayManageLab = !analystMode || actor?.role === "lead";
  const stages: {
    name: string;
    mark: Mark;
    value: string;
    complete: boolean;
  }[] = [
    {
      name: "Run",
      mark: "play",
      value: workflowSample
        ? workflowDevice + " · Sample " + workflowSample
        : "Awaiting telemetry",
      complete: !!workflowSample,
    },
    {
      name: "Analyse",
      mark: "scope",
      value: latest
        ? latest.priority.level + " priority"
        : workflowSample
          ? "Below alert threshold"
          : "Awaiting sample",
      complete: !!workflowSample,
    },
    {
      name: "Respond",
      mark: "shield",
      value: latest?.selected
        ? title(latest.selected)
        : latest
          ? analystMode ? "Awaiting analyst decision" : "Human review"
          : "No action",
      complete: !!latest?.selected,
    },
    {
      name: "Verify",
      mark: "check",
      value: probe
        ? probe.safe && probe.contained
          ? "Checks passed"
          : "Checks failed"
        : "No readback",
      complete: !!(probe?.safe && probe.contained),
    },
  ];
  async function runScenario(path: string, target: string, body?: object) {
    const response = await command(path, body);
    if (response?.sample)
      setScenarioResult({
        sample: response.sample,
        device: target,
        incident: response.incident ?? null,
      });
  }
  return (
    <div className="lv">
      <div className="lv-lab-grid">
        <section className="lv-card">
          <h2>Select scenario</h2>
          <fieldset className="lv-presets">
            <legend className="lv-sr">Scenario presets</legend>
            {presets
              .filter(
                (p) =>
                  options.scenarios.includes(p.scenario) &&
                  options.devices.includes(p.device),
              )
              .map((p) => {
                const checked = device === p.device && scenario === p.scenario;
                return (
                  <label
                    className={checked ? "lv-preset chosen" : "lv-preset"}
                    key={p.device + p.scenario}
                  >
                    <input
                      type="radio"
                      name="campus-preset"
                      checked={checked}
                      onChange={() => {
                        setDevice(p.device);
                        setScenario(p.scenario);
                      }}
                    />
                    <span>
                      <strong>{p.name}</strong>
                      <small>{p.target}</small>
                    </span>
                  </label>
                );
              })}
          </fieldset>
          <div className="lv-pair">
            <label>
              Device
              <select
                value={device}
                onChange={(e) => setDevice(e.target.value)}
              >
                {options.devices.map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Scenario
              <select
                value={scenario}
                onChange={(e) => setScenario(e.target.value)}
              >
                {options.scenarios.map((k) => (
                  <option key={k} value={k}>
                    {title(k)}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </section>
        <section className="lv-card lv-simulation">
          <div className="lv-heading">
            <h2>Simulation</h2>
            <span className={"lv-pill " + (snap.run.running ? "lv-good" : "")}>
              {snap.run.running ? "Running" : "Paused"}
            </span>
          </div>
          <ol className="lv-stages" aria-label="Latest observation workflow">
            {stages.map((stage, index) => (
              <li
                key={stage.name}
                className={stage.complete ? "is-complete" : ""}
              >
                <MarkIcon kind={stage.mark} />
                <strong>{stage.name}</strong>
                <small>{stage.value}</small>
                {index < stages.length - 1 && (
                  <ArrowRight
                    className="lv-arrow"
                    size={19}
                    aria-hidden="true"
                  />
                )}
              </li>
            ))}
          </ol>
          <div className="lv-inject">
            <button
              className="primary"
              disabled={busy || !options.devices.length}
              onClick={() =>
                runScenario("inject", device, { device, scenario })
              }
            >
              <Play size={15} aria-hidden="true" />
              Inject scenario
            </button>
          </div>
          {probe && (
            <div className="lv-outcome">
              <span>Probe result</span>
              <strong>{pct(probe.availability)} service availability</strong>
              <span>Residual {probe.residual} units</span>
            </div>
          )}
          <div className="lv-run-settings">
            <h3>Run settings</h3>
            <p>
              Run {snap.run.id} · Seed {snap.run.seed} · Window {snap.run.tick}
            </p>
            <div className="lv-inline">
              <label>
                Seed
                <input
                  type="number"
                  disabled={!mayManageLab}
                  value={seed}
                  min={0}
                  max={2147483647}
                  onChange={(e) => setSeed(e.target.value)}
                />
              </label>
              <button
                disabled={
                  busy ||
                  !mayManageLab ||
                  seed === "" ||
                  !Number.isInteger(numericSeed) ||
                  numericSeed < 0 ||
                  numericSeed > 2147483647
                }
                onClick={() => command("reset", { seed: numericSeed })}
              >
                Create fresh run
              </button>
            </div>
            <small>{mayManageLab ? "A fresh run archives this session and starts paused." : "Only the lead can create a fresh run."}</small>
          </div>
        </section>
      </div>
      <div className="lv-lab-detail">
        <section className="lv-card">
          <h2>Campus conditions</h2>
          <p>
            {deviceInfo?.name ?? device} · Current capacity{" "}
            {pct(deviceInfo?.condition ?? 1)}
          </p>
          <div className="lv-inline">
            <label>
              Capacity fraction
              <input
                type="number"
                disabled={!mayManageLab}
                min="0"
                max="1"
                step=".01"
                value={capacity}
                onChange={(e) => setCapacity(e.target.value)}
              />
            </label>
            <button
              disabled={
                busy ||
                !mayManageLab ||
                capacity === "" ||
                !Number.isFinite(numericCapacity) ||
                numericCapacity < 0 ||
                numericCapacity > 1
              }
              onClick={() =>
                command("condition", { device, capacity: numericCapacity })
              }
            >
              Apply capacity
            </button>
          </div>
        </section>
        <section className="lv-card">
          <h2>Replay observation</h2>
          {incident ? (
            <>
              <IncidentPicker snap={snap} incident={incident} select={select} />
              <button
                disabled={busy || (analystMode && (!actor || incident.case?.assignee !== actor.username))}
                onClick={() =>
                  runScenario(
                    "incidents/" + incident.id + "/replay",
                    incident.device,
                  )
                }
              >
                Replay selected incident
              </button>
            </>
          ) : (
            <p className="lv-muted">
              Replay becomes available when the detector opens an incident.
            </p>
          )}
        </section>
      </div>
      {latest && (
        <section className="lv-card">
          <div className="lv-heading">
            <h2>Execution timeline</h2>
            <button onClick={() => investigate(latest.id)}>
              Open investigation
            </button>
          </div>
          {recentEvents.length ? (
            <ol className="lv-events">
              {recentEvents.map((event) => (
                <li key={event.seq}>
                  <small>Window {event.tick}</small>
                  <div>
                    <strong>{title(event.event)}</strong>
                  </div>
                </li>
              ))}
            </ol>
          ) : (
            <p className="lv-muted">
              Earlier events are available in the incident investigation.
            </p>
          )}
        </section>
      )}
      <section className="lv-card">
        <div className="lv-heading">
          <h2>Recent telemetry</h2>
          {lastSample && (
            <small>Latest sample · {lastSample.time.slice(11, 19)} UTC</small>
          )}
        </div>
        {lastSample ? (
          <div className="lv-scroll">
            <table>
              <thead>
                <tr>
                  {[
                    "Window",
                    "Device",
                    "Protocol",
                    "Bytes out",
                    "Bytes in",
                    "Packets/s",
                    "Latency",
                  ].map((k) => (
                    <th key={k}>{k}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {snap.telemetry.slice(0, 15).map((row) => (
                  <tr key={row.id}>
                    <td>{row.tick}</td>
                    <td>{row.device}</td>
                    <td>{row.protocol}</td>
                    <td>{row.bytes_sent.toLocaleString()}</td>
                    <td>{row.bytes_received.toLocaleString()}</td>
                    <td>{row.packets_s}</td>
                    <td>{row.latency_ms} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="lv-empty">
            Start the stream or inject a scenario to record telemetry.
          </p>
        )}
      </section>
    </div>
  );
}
