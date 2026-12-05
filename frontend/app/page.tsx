"use client";
import { useEffect, useRef, useState } from "react";
import {
  Building2,
  ChartNoAxesColumnIncreasing,
  FlaskConical,
  House,
  Layers3,
  Menu,
  Network,
  Pause,
  Play,
  ScanSearch,
  ShieldAlert,
  Zap,
} from "lucide-react";
import { Overview } from "./overview";
import { CaseWorkflow } from "./case-workflow";
import { evidenceLabel, IncidentQueue, ResponseEngine, signalName, Timeline } from "./incident-views";
import { PlaybookCatalog, SimulationLab } from "./lab-views";
import { Analytics } from "./analytics";
import { Topology } from "./topology";
import {
  Book,
  CommandResult,
  EventRow,
  Graph,
  Incident,
  Results,
  Session,
  Snap,
  read,
  title,
  utcTimestamp,
} from "./types";

const navigation = [
  {
    view: "Overview",
    icon: House,
    heading: "Security Operations Centre",
    description:
      "Live detection, incident response and service continuity across the campus.",
  },
  {
    view: "Incidents",
    icon: ShieldAlert,
    heading: "Incidents",
    description: "Prioritized incidents and the evidence behind each response.",
  },
  {
    view: "Investigation",
    icon: ScanSearch,
    heading: "Incident investigation",
    description:
      "Observed behaviour, baseline deviations and the incident timeline.",
  },
  {
    view: "Network topology",
    icon: Network,
    heading: "Network topology",
    description:
      "Connected devices, service dependencies and current network conditions.",
  },
  {
    view: "Response safety",
    icon: Zap,
    heading: "Response engine",
    description:
      "Compare predicted impact with policy checks and measured outcomes.",
  },
  {
    view: "Playbooks",
    icon: Layers3,
    heading: "Playbooks",
    description:
      "Automated responses, execution history and recovery controls.",
  },
  {
    view: "ML analytics",
    icon: ChartNoAxesColumnIncreasing,
    heading: "Analytics",
    description:
      "Detection performance and service impact on held-out synthetic telemetry.",
  },
  {
    view: "Simulation lab",
    icon: FlaskConical,
    heading: "Simulation lab",
    description:
      "Run seeded scenarios and inspect their effects on the campus.",
  },
] as const;
type View = (typeof navigation)[number]["view"];
const views = navigation.map((n) => n.view);
const slug = (v: View) => v.toLowerCase().replaceAll(" ", "-");
const empty = (message: string) => <p className="empty">{message}</p>;

function Metric({
  label,
  value,
  note,
}: {
  label: string;
  value: string | number;
  note: string;
}) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
      <small>{note}</small>
    </div>
  );
}

export default function Console() {
  const [view, setView] = useState<View>("Overview");
  const [snap, setSnap] = useState<Snap | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [books, setBooks] = useState<Book[]>([]);
  const [results, setResults] = useState<Results | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [options, setOptions] = useState<{
    devices: string[];
    scenarios: string[];
  }>({ devices: [], scenarios: [] });
  const [selected, select] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [events, setEvents] = useState<EventRow[]>([]);
  const [error, setError] = useState("");
  const [resultError, setResultError] = useState("");
  const [busy, setBusy] = useState(false);
  const pendingCommand = useRef(false);
  const [notice, setNotice] = useState("");
  const [connected, setConnected] = useState(false);
  const i =
    snap?.incidents.find((r) => r.id === selected) ?? snap?.incidents[0];
  const eventSeq = snap?.audit[0]?.seq;
  const analystMode = session?.mode === "analyst";
  const actor = session?.actor ?? null;
  useEffect(() => {
    const hash = () => {
      setView(
        views.find((v) => slug(v) === window.location.hash.slice(1)) ??
          "Overview",
      );
      setNotice("");
    };
    const onHashChange = () => {
      hash();
      setMenuOpen(false);
      window.scrollTo(0, 0);
    };
    hash();
    window.addEventListener("hashchange", onHashChange);
    const controller = new AbortController();
    const signal = controller.signal;
    Promise.all([
      read<Graph>("topology", signal),
      read<Book[]>("playbooks", signal),
      read<typeof options>("scenarios", signal),
    ])
      .then(([g, b, o]) => {
        setGraph(g);
        setBooks(b);
        setOptions(o);
      })
      .catch((e) => {
        if (!signal.aborted) setError(String(e));
      });
    read<Results>("benchmark", signal)
      .then(setResults)
      .catch((e) => {
        if (!signal.aborted) setResultError(String(e));
      });
    read<Session>("session", signal)
      .then(setSession)
      .catch((e) => {
        if (!signal.aborted) setError(String(e));
      });
    const source = new EventSource("/api/events");
    source.addEventListener("snapshot", (e) => {
      setSnap(JSON.parse(e.data));
      setConnected(true);
    });
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    return () => {
      source.close();
      controller.abort();
      window.removeEventListener("hashchange", onHashChange);
    };
  }, []);
  useEffect(() => {
    if (
      !i ||
      !["Investigation", "Playbooks", "Response safety"].includes(view)
    ) {
      setEvents([]);
      return;
    }
    const abort = new AbortController();
    read<{ events: EventRow[] }>("incidents/" + i.id, abort.signal)
      .then((r) => setEvents(r.events))
      .catch((e) => {
        if (!abort.signal.aborted) setError(String(e));
      });
    return () => abort.abort();
  }, [i?.id, eventSeq, view]);
  const navigate = (v: View) => {
    window.location.hash = slug(v);
    setView(v);
  };
  const open = (id: string) => {
    select(id);
    navigate("Investigation");
  };
  async function command(
    path: string,
    body?: object,
  ): Promise<CommandResult | null> {
    if (pendingCommand.current) return null;
    pendingCommand.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await fetch("/api/" + path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: body && JSON.stringify(body),
      });
      const data: CommandResult & { detail?: unknown } = await res.json();
      if (!res.ok) {
        if (res.status === 409) {
          const latest = await read<Snap>("snapshot").catch(() => null);
          if (latest) setSnap(latest);
        }
        throw Error(
          typeof data.detail === "string"
            ? data.detail
            : "Invalid command (" + res.status + ")",
        );
      }
      if (data.incident) select(data.incident.id);
      if (path === "reset") select("");
      setSnap(await read<Snap>("snapshot"));
      setNotice(
        data.incident
          ? data.incident.id + " · " + title(data.incident.state)
          : data.state
            ? title(data.state)
            : path === "inject"
              ? "Observation recorded without raising an incident."
              : "Command recorded.",
      );
      return data;
    } catch (e) {
      setError(String(e));
      return null;
    } finally {
      pendingCommand.current = false;
      setBusy(false);
    }
  }
  const running = Boolean(snap?.run.running);
  const selectedPicker = i && (
    <label className="picker">
      Incident
      <select value={i.id} onChange={(e) => select(e.target.value)}>
        {snap?.incidents.map((r) => (
          <option key={r.id} value={r.id}>
            {r.id} · {r.device} · {title(r.state)}
          </option>
        ))}
      </select>
    </label>
  );
  const page = navigation.find((n) => n.view === view)!;
  const reviews =
    snap?.incidents.filter((r) =>
      analystMode ? r.case?.status === "escalated" : r.state === "human_review"
    ).length ?? 0;
  const liveEvents = events.filter((e) => e.incident === i?.id);
  const receivedAt = i?.received_at ?? snap?.telemetry.find((row) => row.id === i?.last_sample)?.received_at;
  return (
    <div className="shell">
      <aside className="rail">
        <div className="rail-heading">
          <a className="brand" href="#overview" aria-label="O3 overview">
            <span className="brand-mark">
              <img src="/o3-logo.png" alt="" width={1254} height={1254} />
            </span>
            <span className="brand-caption">BY TEAM IRIS</span>
          </a>
          <button
            className="nav-toggle"
            aria-expanded={menuOpen}
            aria-controls="workspace-nav"
            onClick={() => setMenuOpen((v) => !v)}
          >
            <Menu size={17} />
            Menu
          </button>
        </div>
        <nav
          id="workspace-nav"
          className={menuOpen ? "is-open" : ""}
          aria-label="Workspace"
        >
          {navigation.map((n) => (
            <a
              key={n.view}
              href={"#" + slug(n.view)}
              aria-current={view === n.view ? "page" : undefined}
              onClick={() => setMenuOpen(false)}
            >
              <n.icon aria-hidden="true" />
              {n.view}
              {n.view === "Incidents" && reviews > 0 && (
                <span aria-hidden="true" className="nav-count">
                  {reviews}
                </span>
              )}
            </a>
          ))}
        </nav>
        <footer className="rail-footer">
          <span
            className={"status-dot " + (connected ? "online" : "waiting")}
          />
          <div>
            <strong>{connected ? "SOC connected" : "Connecting"}</strong>
            <small>Synthetic campus lab</small>
          </div>
        </footer>
      </aside>
      <main className="main-area">
        <header className="app-header">
          <div className="page-heading">
            <h1>{page.heading}</h1>
            <p>{page.description}</p>
          </div>
          <div className="header-tools">
            <span className="environment">
              <Building2 size={16} />
              Smart campus <span>(Sim)</span>
            </span>
            <span className="clock-state">
              <span
                className={
                  "status-dot " +
                  (!connected ? "waiting" : running ? "online" : "")
                }
              />
              {!connected ? "Connecting" : running ? "Streaming" : "Paused"}
            </span>
            {analystMode && actor && (
              <span className="analyst-identity" aria-label="Signed-in operator">
                <strong>{actor.username}</strong>
                <span>{actor.role === "lead" ? "Lead" : "Analyst"}</span>
              </span>
            )}
            {snap && (
              <button
                className="stream-toggle"
                disabled={busy}
                onClick={() =>
                  command("simulation/" + (running ? "pause" : "start"))
                }
              >
                {running ? <Pause size={15} /> : <Play size={15} />}{" "}
                {running ? "Pause stream" : "Start stream"}
              </button>
            )}
          </div>
        </header>
        <div className="content">
          <div role="status" className={error || notice ? "notice" : ""}>
            {error || notice}
          </div>
          {!snap && empty("Connecting to the local campus API…")}
          {snap && view === "Overview" && (
            <Overview
              snap={snap}
              graph={graph}
              incident={i}
              open={open}
              showQueue={() => navigate("Incidents")}
              showGraph={() => navigate("Network topology")}
            />
          )}
          {snap &&
            view === "Network topology" &&
            (graph ? (
              <Topology
                graph={graph}
                snap={snap}
                incident={i}
                onInvestigate={open}
              />
            ) : (
              empty("Loading dependency graph…")
            ))}
          {snap && view === "Incidents" && (
            <IncidentQueue
              snap={snap}
              selected={i}
              analystMode={analystMode}
              actor={actor}
              choose={select}
              open={open}
              compare={(id) => {
                select(id);
                navigate("Response safety");
              }}
            />
          )}
          {snap &&
            ["Investigation", "Response safety"].includes(view) &&
            !i &&
            empty(
              "Inject a scenario in the Simulation lab to investigate its response.",
            )}
          {i &&
            ["Investigation", "Response safety"].includes(view) &&
            selectedPicker}
          {i && view === "Investigation" && (
            <>
              <div className="metrics">
                <Metric
                  label="Priority"
                  value={i.priority.level}
                  note={i.priority.score + " / 100"}
                />
                <Metric
                  label={analystMode ? "Detection score" : "Hybrid score"}
                  value={i.detection.score.toFixed(3)}
                  note={"Threshold " + i.detection.threshold.toFixed(3)}
                />
                <Metric
                  label="Related observations"
                  value={i.count}
                  note={i.device}
                />
                <Metric
                  label="State"
                  value={title(analystMode ? i.case?.status ?? i.state : i.state)}
                  note={analystMode ? i.case?.assignee ?? "Unassigned" : title(i.policy)}
                />
              </div>
              {analystMode && (
                <CaseWorkflow key={i.id} incident={i} actor={actor} busy={busy} command={command} />
              )}
              <div className="split">
                <section className="panel">
                  <h2>Detection evidence</h2>
                  {analystMode && (
                    <>
                      <p><strong>{signalName(i)}</strong> on {snap?.devices.find((device) => device.id === i.device)?.name ?? i.device}.</p>
                      <dl className="rowfacts">
                        <div>
                          <dt>Simulated event time</dt>
                          <dd><time dateTime={i.latest.time}>{utcTimestamp(i.latest.time)}</time></dd>
                        </div>
                        <div>
                          <dt>Receipt time</dt>
                          <dd><time dateTime={receivedAt ?? undefined}>{utcTimestamp(receivedAt)}</time></dd>
                        </div>
                      </dl>
                    </>
                  )}
                  <table>
                    <thead>
                      <tr>
                        <th>{analystMode ? "Signal" : "Feature"}</th>
                        <th>Observed</th>
                        <th>{analystMode ? "Normal baseline (median)" : "Benign median"}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {i.detection.evidence.map((e) => (
                        <tr key={e.feature}>
                          <td>{analystMode ? evidenceLabel(e.feature) : title(e.feature)}</td>
                          <td>{e.value}</td>
                          <td>{e.baseline}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p>Agreement from {i.detection.votes} of 4 detectors.</p>
                  <details>
                    <summary>{analystMode ? "Raw synthetic telemetry" : "Observed telemetry"}</summary>
                    <pre>{JSON.stringify(i.latest, null, 2)}</pre>
                  </details>
                </section>
                <section className="panel">
                  <h2>Priority factors</h2>
                  <ul className="facts">
                    {Object.entries(i.priority.factors).map(([k, v]) => (
                      <li key={k}>
                        {title(k)}
                        <strong>{v}</strong>
                      </li>
                    ))}
                  </ul>
                  <p>
                    Dependent services ∙{" "}
                    {i.priority.downstream.map(title).join(", ")}
                  </p>
                </section>
              </div>
              <section className="panel">
                <div className="panelhead">
                  <h2>Incident timeline</h2>
                  <button
                    className="link"
                    onClick={() => navigate("Response safety")}
                  >
                    Compare responses
                  </button>
                </div>
                <Timeline events={liveEvents} analystMode={analystMode} />
              </section>
            </>
          )}
          {i && snap && view === "Response safety" && (
            <ResponseEngine
              i={i}
              snap={snap}
              events={liveEvents}
              analystMode={analystMode}
              actor={actor}
              busy={busy}
              command={command}
              openPlaybook={() => navigate("Playbooks")}
            />
          )}
          {snap && view === "Playbooks" && (
            <PlaybookCatalog
              books={books}
              snap={snap}
              incident={i}
              events={liveEvents}
              analystMode={analystMode}
              actor={actor}
              select={select}
              busy={busy}
              command={command}
            />
          )}
          {snap && view === "Simulation lab" && (
            <SimulationLab
              key={snap.run.id}
              snap={snap}
              options={options}
              incident={i}
              analystMode={analystMode}
              actor={actor}
              select={select}
              busy={busy}
              command={command}
              investigate={open}
            />
          )}
          {view === "ML analytics" &&
            (results ? (
              <Analytics data={results} />
            ) : (
              empty(resultError || "Loading the measured benchmark…")
            ))}
        </div>
      </main>
    </div>
  );
}
