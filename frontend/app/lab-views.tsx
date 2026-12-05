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
  elapsed_ms: number;
  scenario_sha256: string;
  detection: { index: number; device: string; truth: boolean; flagged: boolean; score: number }[];
  strategies: Record<string, { proposed_actions: Record<string, string>; failures: string[] }>;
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
  status: "queued" | "running" | "complete" | "cancelled" | "failed";
  progress: number;
  total: number;
  current_family?: string | null;
  result?: ArenaResult | null;
  error?: string | null;
};

function ArenaPanel() {
  const [job, setJob] = useState<ArenaJob | null>(null);
  const [suite, setSuite] = useState<"quick" | "comprehensive">("quick");
  const [seed, setSeed] = useState("2027");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState("");
  useEffect(() => {
    let active = true;
    fetch("/api/arena/jobs/latest", { cache: "no-store" })
      .then(async (response) => {
        if (response.status === 404) return null;
        if (!response.ok) throw Error("Could not load the latest Arena report");
        return (await response.json()) as ArenaJob;
      })
      .then((latest) => {
        if (active && latest) setJob(latest);
      })
      .catch((reason) => {
        if (active) setError(String(reason));
      });
    return () => {
      active = false;
    };
  }, []);
  useEffect(() => {
    if (!job || !["queued", "running"].includes(job.status)) return;
    let active = true;
    const poll = async () => {
      try {
        const response = await fetch("/api/arena/jobs/" + job.id, { cache: "no-store" });
        if (!response.ok) throw Error("Could not update Arena progress");
        const next = (await response.json()) as ArenaJob;
        if (active) setJob(next);
      } catch (reason) {
        if (active) setError(String(reason));
      }
    };
    const timer = window.setInterval(() => void poll(), 900);
    void poll();
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [job?.id, job?.status]);
  async function start(nextSuite = suite, replay?: string) {
    setWorking(true);
    setError("");
    try {
      const response = replay
        ? await fetch("/api/arena/jobs/" + job?.id + "/replay", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ scenario_id: replay }),
          })
        : await fetch("/api/arena/jobs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ suite: nextSuite, seed: Number(seed) }),
          });
      const data = (await response.json()) as ArenaJob & { detail?: unknown };
      if (!response.ok)
        throw Error(typeof data.detail === "string" ? data.detail : "Could not start Arena suite");
      setJob(data);
      setExpanded("");
    } catch (reason) {
      setError(String(reason));
    } finally {
      setWorking(false);
    }
  }
  async function cancel() {
    if (!job) return;
    try {
      const response = await fetch("/api/arena/jobs/" + job.id + "/cancel", { method: "POST" });
      if (!response.ok) throw Error("Could not cancel Arena suite");
      setJob((await response.json()) as ArenaJob);
    } catch (reason) {
      setError(String(reason));
    }
  }
  async function download(format: "json" | "csv") {
    if (!job) return;
    try {
      const response = await fetch("/api/arena/jobs/" + job.id + "/export?format=" + format);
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
    o3_foresight_joint: "O3 Foresight joint",
  };
  return (
    <section className="lv-card arena-panel" aria-label="O3 Arena">
      <div className="lv-heading">
        <div>
          <h2>O3 Arena · defensive evaluation</h2>
          <p>Seeded synthetic cases compare the existing detector and response policies against the temporal simulator.</p>
        </div>
        {job && <span className="lv-pill">{job.status}</span>}
      </div>
      <div className="arena-controls">
        <label>
          Suite
          <select value={suite} onChange={(event) => setSuite(event.target.value as "quick" | "comprehensive")}>
            <option value="quick">Quick · 12 seeded cases</option>
            <option value="comprehensive">Comprehensive · 120 seeded cases</option>
          </select>
        </label>
        <label>
          Seed
          <input type="number" min="0" max="2147483647" value={seed} onChange={(event) => setSeed(event.target.value)} />
        </label>
        <button className="primary" disabled={working || !Number.isInteger(Number(seed)) || Number(seed) < 0} onClick={() => void start()}>
          {working ? "Starting…" : "Run Arena suite"}
        </button>
        {job && ["queued", "running"].includes(job.status) && <button onClick={() => void cancel()}>Cancel run</button>}
      </div>
      {job && ["queued", "running"].includes(job.status) && (
        <div className="arena-progress" role="status">
          <progress value={job.progress} max={job.total || 1} />
          <span>{job.progress} / {job.total} · {job.current_family ?? "Starting"}</span>
        </div>
      )}
      {error && <p className="foresight-error" role="alert">{error}</p>}
      {job?.status === "failed" && <p className="foresight-error">{job.error}</p>}
      {report && (
        <>
          <div className="arena-report-head">
            <span>{report.completed_scenarios} / {report.requested_scenarios} cases · seed {report.seed}</span>
            <span>{report.failure_count} reported failures · model warm-up {report.runtime_model_warmup_ms.toFixed(0)} ms</span>
            <div>
              <button onClick={() => void download("json")}>Export JSON</button>
              <button onClick={() => void download("csv")}>Export CSV</button>
            </div>
          </div>
          <div className="lv-scroll">
            <table className="arena-table">
              <thead>
                <tr>
                  <th>Response method</th>
                  <th>Threat containment</th>
                  <th>Detection recall</th>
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
                    <td>{pct(values.threat_containment_rate)}</td>
                    <td>{pct(values.case_detection_recall)}</td>
                    <td>{pct(values.mean_weighted_availability_60s)}</td>
                    <td>{values.service_floor_violation_replicates}</td>
                    <td>{values.human_review_cases}</td>
                    <td>{values.rollback_success_rate == null ? "—" : pct(values.rollback_success_rate)}</td>
                    <td>{values.mean_response_latency_ms.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="arena-summary-note">
            <span>Seed manifest · {report.manifest_sha256.slice(0, 20)}…</span>
            <span>Isolated simulator · production detector unchanged</span>
          </div>
          <details className="arena-failures">
            <summary>Review and replay scenarios ({issues.length + report.runner_failures.length})</summary>
            {report.runner_failures.map((failure) => (
              <div className="arena-case" key={failure.scenario_id}>
                <strong>{failure.scenario_id} · {title(failure.family)}</strong>
                <span>{failure.error}</span>
              </div>
            ))}
            {issues.map((scenario) => {
              const categories = [...new Set(Object.values(scenario.strategies).flatMap((strategy) => strategy.failures))];
              return (
                <article className="arena-case" key={scenario.scenario_id}>
                  <div className="arena-case-head">
                    <button onClick={() => setExpanded(expanded === scenario.scenario_id ? "" : scenario.scenario_id)}>
                      {scenario.scenario_id} · {title(scenario.family)}
                    </button>
                    <button disabled={working || !job} onClick={() => void start("quick", scenario.scenario_id)}>Replay exact seed</button>
                  </div>
                  <small>{categories.map(title).join(" · ")} · seed {scenario.seed}</small>
                  {expanded === scenario.scenario_id && (
                    <pre>{JSON.stringify({ detection: scenario.detection, strategies: scenario.strategies, scenario_sha256: scenario.scenario_sha256 }, null, 2)}</pre>
                  )}
                </article>
              );
            })}
          </details>
        </>
      )}
    </section>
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
      <ArenaPanel />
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
