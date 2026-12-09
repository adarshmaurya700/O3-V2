"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import {
  Activity, BellRing, BookOpen, ChevronRight, ClipboardList, FlaskConical, History,
  House, LockKeyhole, Menu, Moon, Network, PanelLeftClose, PanelLeftOpen, Pause, Play,
  ScanLine, Settings2, ShieldAlert, Sun, Waves,
} from "lucide-react";
import { Overview } from "./overview";
import { IncidentQueue, IncidentWorkspace } from "./incident-views";
import { Horizon } from "./horizon";
import { Crucible, PlaybookCatalog, SimulationLab } from "./lab-views";
import { Analytics } from "./analytics";
import type { ImpactForecast } from "./network-model";
import { ActionCenter, AlertSummaries, RecordExplorer, SessionSettings } from "./operations-views";
import { type Book, type CommandResult, type EventRow, type Graph, type Incident, type Results, type Session, type Snap, read, title } from "./types";

const NetworkExplorer = dynamic(() => import("./topology").then((module) => module.NetworkExplorer), {
  loading: () => <p className="panel">Loading Network Explorer…</p>,
});

const sections = [
  { label: "Security Operations", items: [
    { id: "overview", label: "Overview", icon: House },
    { id: "incidents", label: "Incidents", icon: ShieldAlert },
    { id: "alerts", label: "Alerts", icon: BellRing },
    { id: "log-explorer", label: "Log Explorer", icon: ScanLine },
    { id: "network-topology", label: "Assets & Topology", icon: Network },
  ] },
  { label: "Response", items: [
    { id: "action-center", label: "Action Center", icon: ClipboardList },
    { id: "horizon", label: "Horizon", icon: Waves },
    { id: "playbooks", label: "Playbooks", icon: BookOpen },
  ] },
  { label: "Evaluation", items: [
    { id: "ml-analytics", label: "ML Analytics", icon: Activity },
    { id: "crucible", label: "Crucible", icon: FlaskConical },
  ] },
  { label: "Administration", items: [
    { id: "audit-history", label: "Audit History", icon: History },
    { id: "settings", label: "Session & Settings", icon: Settings2 },
  ] },
] as const;

const pages = {
  overview: ["Security Operations Centre", "Monitor the synthetic campus, triage incidents and track service continuity."],
  incidents: ["Incidents", "Prioritize the queue and open an investigation."],
  investigation: ["Incident investigation", ""],
  alerts: ["Alerts", "Review detections, triage alerts and trace their evidence."],
  "log-explorer": ["Log Explorer", "Search recorded five-second telemetry windows from the simulated campus."],
  "network-topology": ["Assets & Network Topology", "Explore modeled campus paths, operational dependencies and Horizon forecasts."],
  "action-center": ["Action Center", "Review escalations, active controls and response outcomes."],
  horizon: ["Horizon", "Forecast the impact of a simulated response before applying it."],
  playbooks: ["Playbooks", "Review response procedures and manage recovery for a selected incident."],
  "ml-analytics": ["ML Analytics", "Inspect detector and response results from synthetic evaluations."],
  crucible: ["Crucible", "Run seeded evaluations and replay observed failures."],
  "audit-history": ["Audit History", "Inspect recorded transitions and attributed decisions by run."],
  settings: ["Analyst Session and Settings", "Review your session and console preferences."],
  "simulation-lab": ["Simulation lab", "Manage the synthetic telemetry stream, device conditions and seed."],
} as const;
type View = keyof typeof pages;
type Route = { view: View; incidentId: string; alertId?: string; runId?: number; networkImpact?: boolean; crucibleJobId?: string };
type Run = { id: number; seed: number; tick: number; current: boolean };
type Detail = { id: string; runId: number; incident?: Incident; events: EventRow[]; error?: string };
const readDetail = new Set<View>(["investigation", "horizon", "playbooks"]);
const investigationViews = new Set<View>(["incidents", "investigation", "alerts", "log-explorer", "audit-history"]);

function currentRoute(): Route {
  const [fragment, query] = window.location.hash.slice(1).split("?", 2);
  const requested = fragment === "response-safety" ? "horizon" : fragment;
  const params = new URLSearchParams(query);
  const run = params.get("run");
  const runId = run && /^\d+$/.test(run) ? Number(run) : NaN;
  return {
    view: Object.hasOwn(pages, requested) ? requested as View : "overview",
    incidentId: params.get("incident") ?? "",
    alertId: params.get("alert") ?? undefined,
    runId: Number.isSafeInteger(runId) && runId > 0 ? runId : undefined,
    networkImpact: params.get("mode") === "impact",
    crucibleJobId: params.get("job") || undefined,
  };
}

function routeHash(view: View, incidentId = "", runId?: number, alertId?: string) {
  const query = new URLSearchParams();
  if (incidentId) query.set("incident", incidentId);
  if (alertId) query.set("alert", alertId);
  if (runId) query.set("run", String(runId));
  const search = query.toString();
  return "#" + view + (search ? "?" + search : "");
}

export default function Console() {
  const [route, setRoute] = useState<Route>({ view: "overview", incidentId: "" });
  const { view, incidentId } = route;
  const [snap, setSnap] = useState<Snap | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [books, setBooks] = useState<Book[] | null>(null);
  const [results, setResults] = useState<Results | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [runError, setRunError] = useState("");
  const [options, setOptions] = useState<{ devices: string[]; scenarios: string[] } | null>(null);
  const [selected, setSelected] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [networkPreview, setNetworkPreview] = useState<ImpactForecast | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [error, setError] = useState("");
  const [resultError, setResultError] = useState("");
  const [busy, setBusy] = useState(false);
  const pendingCommand = useRef(false);
  const [notice, setNotice] = useState("");
  const [connection, setConnection] = useState<"connecting" | "connected" | "reconnecting">("connecting");
  const inInvestigation = investigationViews.has(view);
  const currentRunId = snap?.run.id;
  const runId = (inInvestigation ? route.runId : undefined) ?? currentRunId;
  const archived = Boolean(runId && currentRunId && runId < currentRunId);
  const i = incidentId
    ? snap?.incidents.find((row) => row.id === incidentId)
    : snap?.incidents.find((row) => row.id === selected) ?? snap?.incidents[0];
  const liveId = runId === currentRunId ? i?.id : undefined;
  const chosenId = view === "investigation" ? incidentId || liveId : i?.id;
  const activeDetail = detail?.id === chosenId && detail?.runId === runId ? detail : null;
  const inspected = view === "investigation" && (runId === currentRunId ? i ?? activeDetail?.incident : activeDetail?.incident);
  const eventSeq = runId === currentRunId ? snap?.audit[0]?.seq : undefined;
  const analystMode = session?.mode === "analyst";
  const actor = session?.actor ?? null;
  const group = sections.find((section) => section.items.some((item) => item.id === view));
  const sectionLabel = group?.label ?? (view === "investigation" ? "Security Operations" : "Simulation");

  useEffect(() => {
    const updateRoute = () => {
      const next = currentRoute();
      setRoute(next);
      setMenuOpen(false);
      setNotice("");
      window.scrollTo(0, 0);
    };
    updateRoute();
    try {
      setTheme(localStorage.getItem("o3v2.theme") === "dark" ? "dark" : "light");
      setCollapsed(localStorage.getItem("o3v2.sidebar") === "collapsed");
    } catch { /* preferences are optional */ }
    window.addEventListener("hashchange", updateRoute);
    const controller = new AbortController();
    const signal = controller.signal;
    const reportError = (failure: unknown) => { if (!signal.aborted) setError(String(failure)); };
    read<Graph>("topology", signal).then(setGraph).catch(reportError);
    read<Book[]>("playbooks", signal).then(setBooks).catch(reportError);
    read<{ devices: string[]; scenarios: string[] }>("scenarios", signal).then(setOptions).catch(reportError);
    read<Session>("session", signal).then(setSession).catch(reportError);
    const source = new EventSource("/api/events");
    source.addEventListener("snapshot", (event) => {
      setSnap(JSON.parse(event.data));
      setConnection("connected");
    });
    source.onopen = () => setConnection("connected");
    source.onerror = () => setConnection("reconnecting");
    return () => {
      source.close();
      controller.abort();
      window.removeEventListener("hashchange", updateRoute);
    };
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  useEffect(() => {
    if (!inInvestigation || !currentRunId) return;
    const controller = new AbortController();
    read<Run[]>("runs", controller.signal).then((list) => {
      if (!controller.signal.aborted) {
        setRuns(list);
        setRunError("");
      }
    }).catch((failure) => {
      if (!controller.signal.aborted) setRunError(String(failure));
    });
    return () => controller.abort();
  }, [inInvestigation, currentRunId]);

  useEffect(() => {
    if (view !== "ml-analytics" || results) return;
    const controller = new AbortController();
    read<Results>("benchmark", controller.signal).then(setResults).catch((failure) => {
      if (!controller.signal.aborted) setResultError(String(failure));
    });
    return () => controller.abort();
  }, [view, results]);

  useEffect(() => {
    if (!chosenId || !runId || !readDetail.has(view)) return;
    const controller = new AbortController();
    read<{ incident: Incident; events: EventRow[] }>("incidents/" + encodeURIComponent(chosenId) + "?run=" + runId, controller.signal)
      .then((response) => {
        if (!controller.signal.aborted) setDetail({ id: chosenId, runId, ...response });
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setDetail({ id: chosenId, runId, events: [], error: String(failure) });
      });
    return () => controller.abort();
  }, [chosenId, runId, eventSeq, view]);

  function changeTheme(next: "light" | "dark") {
    setTheme(next);
    try { localStorage.setItem("o3v2.theme", next); } catch { /* use in-memory preference */ }
  }

  function toggleSidebar() {
    const next = !collapsed;
    setCollapsed(next);
    try { localStorage.setItem("o3v2.sidebar", next ? "collapsed" : "expanded"); } catch { /* use in-memory preference */ }
  }

  function choose(id: string) {
    setSelected(id);
    if (!readDetail.has(view)) return;
    const nextRun = id && view === "investigation" ? currentRunId : undefined;
    window.history.replaceState(null, "", routeHash(view, id, nextRun));
    setRoute({ view, incidentId: id, runId: nextRun });
  }

  function navigate(next: View, id = "") {
    window.location.hash = routeHash(next, id);
  }

  function open(id: string, targetRun = currentRunId) {
    if (targetRun === currentRunId) setSelected(id);
    window.location.hash = routeHash("investigation", id, targetRun);
  }

  function selectRun(targetRun: number) {
    const next = view === "investigation" ? "incidents" : view;
    window.location.hash = routeHash(next, "", targetRun === currentRunId ? undefined : targetRun);
  }

  function setAlert(alertId?: string, targetRun = route.runId) {
    window.history.replaceState(null, "", routeHash("alerts", "", targetRun, alertId));
    setRoute({ view: "alerts", incidentId: "", runId: targetRun, alertId });
  }

  function selectCrucibleJob(id: string) {
    if (currentRoute().view !== "crucible") return;
    window.location.hash = "#crucible" + (id ? "?" + new URLSearchParams({ job: id }) : "");
  }

  async function command(path: string, body?: object): Promise<CommandResult | null> {
    if (pendingCommand.current || (view === "investigation" && runId !== currentRunId)) return null;
    pendingCommand.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/" + path, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: body && JSON.stringify(body),
      });
      const data: CommandResult & { detail?: unknown } = await response.json();
      if (!response.ok) {
        if (response.status === 409) {
          const latest = await read<Snap>("snapshot").catch(() => null);
          if (latest) setSnap(latest);
        }
        throw Error(typeof data.detail === "string" ? data.detail : "Invalid command (" + response.status + ")");
      }
      if (data.incident) choose(data.incident.id);
      if (path === "reset") choose("");
      // Refresh the displays independently from the outcome of the saved command.
      read<Snap>("snapshot").then(setSnap).catch((failure) => setError(String(failure)));
      setNotice(data.incident ? data.incident.id + " · " + title(data.incident.state)
        : data.state ? title(data.state)
        : path === "inject" ? "Observation recorded without raising an incident." : "Command recorded.");
      return data;
    } catch (failure) {
      setError(String(failure));
      return null;
    } finally {
      pendingCommand.current = false;
      setBusy(false);
    }
  }

  const liveEvents = activeDetail?.events ?? [];
  const selectedControls = view === "horizon" && i ? (
    <label className="picker soc-picker">
      Incident
      <select value={i.id} onChange={(event) => choose(event.target.value)}>
        {snap?.incidents.map((row) => (
          <option key={row.id} value={row.id}>{row.id} · {row.device} · {title(row.kind)}</option>
        ))}
      </select>
    </label>
  ) : null;
  const running = Boolean(snap?.run.running);
  const [heading, description] = pages[view];

  return (
    <div className={"shell enterprise-shell" + (collapsed ? " is-collapsed" : "")}>
      <a className="skip-to-content" href="#main-content" onClick={(event) => {
        event.preventDefault();
        document.getElementById("main-content")?.focus();
      }}>Skip to content</a>
      <aside className="rail">
        <div className="rail-heading">
          <a className="brand" href="#overview" aria-label="O3 overview">
            <span className="brand-mark"><img src="/o3-logo.png" alt="" width={1254} height={1254} /></span>
            <span className="brand-text"><strong>O3</strong><span>Security Operations</span></span>
          </a>
          <button className="soc-icon rail-collapse" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick={toggleSidebar}>
            {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>
          <button className="nav-toggle" aria-expanded={menuOpen} aria-controls="workspace-nav" onClick={() => setMenuOpen(!menuOpen)}>
            <Menu size={17} /> Menu
          </button>
        </div>
        <nav id="workspace-nav" className={menuOpen ? "is-open" : ""} aria-label="Workspace">
          {sections.map((section) => (
            <div className="nav-section" key={section.label}>
              <span className="nav-section-label">{section.label}</span>
              {section.items.map(({ id, label, icon: Icon }) => (
                <a key={id} href={routeHash(id, readDetail.has(id) && !archived ? i?.id : undefined,
                  investigationViews.has(id) && inInvestigation ? route.runId : undefined)}
                  aria-current={view === id ? "page" : undefined} aria-label={label} title={label}
                  className={view === "investigation" && id === "incidents" ? "nav-parent" : undefined}
                  onClick={() => setMenuOpen(false)}>
                  <Icon aria-hidden="true" /><span>{label}</span>
                </a>
              ))}
            </div>
          ))}
          <div className="nav-section nav-simulation">
            <span className="nav-section-label">Simulation</span>
            <a href="#simulation-lab" aria-current={view === "simulation-lab" ? "page" : undefined} aria-label="Simulation lab" title="Simulation lab" onClick={() => setMenuOpen(false)}>
              <FlaskConical aria-hidden="true" /><span>Simulation lab</span>
            </a>
          </div>
        </nav>
        <footer className="rail-footer">
          <span className={"status-dot " + (connection === "connected" ? "online" : "waiting")} />
          <div><strong>{connection === "connected" ? "Local API connected" : "Local API " + connection}</strong><small>Synthetic campus</small></div>
        </footer>
      </aside>
      <main className="main-area" id="main-content" tabIndex={-1}>
        <div className="workspace-bar">
          <div className="breadcrumbs">
            <span>{sectionLabel}</span><ChevronRight size={13} aria-hidden="true" />
            {view === "investigation" ? <a href={routeHash("incidents", "", route.runId)}>Incidents</a> : <strong>{heading}</strong>}
          </div>
          <div className="workspace-tools">
            <span className="workspace-mode" title="Telemetry and response effects are simulated">
              <span className="status-dot online" />{session ? (analystMode ? "Analyst mode" : "Simulation mode") : "Loading session"}
            </span>
            {actor && <a className="operator" aria-label="Signed-in operator" href="#settings"><strong>{actor.username}</strong><span>{actor.role === "lead" ? "Lead" : "Analyst"}</span></a>}
            <button className="soc-icon" aria-label={theme === "light" ? "Use dark theme" : "Use light theme"} title={theme === "light" ? "Use dark theme" : "Use light theme"} onClick={() => changeTheme(theme === "light" ? "dark" : "light")}>
              {theme === "light" ? <Moon size={16} /> : <Sun size={16} />}
            </button>
          </div>
        </div>
        {(view !== "investigation" || !inspected) && (
          <header className="app-header">
            <div className="page-heading"><h1>{heading}</h1>{description && <p>{description}</p>}</div>
            <div className="header-tools">
              {snap && runId && inInvestigation ? (
                <label className="soc-filter run-selector">Investigation run
                  <select value={runId} onChange={(event) => selectRun(Number(event.target.value))}>
                    <option value={snap.run.id}>Current run {snap.run.id} · Seed {snap.run.seed}</option>
                    {runs.filter((run) => run.id < snap.run.id).map((run) => (
                      <option key={run.id} value={run.id}>Archived run {run.id} · Seed {run.seed}</option>
                    ))}
                    {runId !== snap.run.id && !runs.some((run) => run.id === runId && run.id < snap.run.id) && (
                      <option value={runId}>Run {runId}</option>
                    )}
                  </select>
                </label>
              ) : snap && <span className="run-indicator" title="Current synthetic run">Run {snap.run.id} <span>·</span> Seed {snap.run.seed}</span>}
              {snap && (view === "overview" || view === "simulation-lab") && (
                <button className="stream-toggle" disabled={busy} onClick={() => command("simulation/" + (running ? "pause" : "start"))}>
                  {running ? <Pause size={15} /> : <Play size={15} />}{running ? "Pause stream" : "Start stream"}
                </button>
              )}
            </div>
          </header>
        )}
        <div className="content soc-content">
          <div role="status" className={error || notice ? "notice" : ""}>{error || notice}</div>
          {inInvestigation && runError && <p className="notice" role="status">Could not load the run list. {runError}</p>}
          {inInvestigation && archived && <p className="archived-run" role="status">
            <LockKeyhole size={15} aria-hidden="true" /><strong>Archived run {runId} · Read-only</strong>
          </p>}
          {connection === "reconnecting" && <p className="notice">Connection interrupted. Retrying the local telemetry stream.</p>}
          {!snap && view !== "settings" && <p className="panel empty">Waiting for the local campus API…</p>}
          {snap && view === "overview" && <Overview snap={snap} graph={graph} analystMode={analystMode} open={open} showQueue={() => navigate("incidents")} showGraph={() => navigate("network-topology")} />}
          {snap && runId && view === "incidents" && <IncidentQueue key={runId} snap={snap} runId={runId} archived={archived} selected={runId === currentRunId ? i : undefined} analystMode={analystMode} actor={actor} choose={choose} open={open} compare={(id) => navigate("horizon", id)} />}
          {snap && runId && view === "alerts" && <AlertSummaries key={runId} snap={snap} runId={runId} archived={archived} open={open} initialAlertId={route.alertId} onOpenAlert={setAlert} onCloseAlert={() => setAlert()} />}
          {snap && runId && view === "log-explorer" && <RecordExplorer key={"telemetry-" + runId} kind="telemetry" snap={snap} runId={runId} open={open} />}
          {snap && view === "network-topology" && (graph ? <NetworkExplorer
            key={route.networkImpact ? "impact" : "explorer"} graph={graph} snap={snap} incident={i} initialImpact={Boolean(route.networkImpact)}
            preview={networkPreview} onInvestigate={open} onHorizon={(id) => navigate("horizon", id)}
          /> : <p className="panel">Loading topology…</p>)}
          {snap && view === "action-center" && <ActionCenter snap={snap} analystMode={analystMode} open={open} plan={(id) => navigate("horizon", id)} recover={(id) => navigate("playbooks", id)} />}
          {snap && runId && view === "audit-history" && <RecordExplorer key={"audit-" + runId} kind="audit" snap={snap} runId={runId} open={open} />}
          {view === "settings" && <SessionSettings theme={theme} setTheme={changeTheme} session={session} />}
          {snap && view === "investigation" && !inspected && <section className="panel">
            <p>{chosenId && !activeDetail ? "Loading incident evidence…" : activeDetail?.error ?? "There are no incidents in the selected run."}</p>
            <a href={routeHash("incidents", "", route.runId)}>Back to incidents</a>
          </section>}
          {snap && view === "horizon" && !i && <section className="panel">
            <p>{incidentId ? "This incident is unavailable in the current run." : "There are no incidents in the current run."}</p>
            <a href={incidentId ? "#incidents" : "#simulation-lab"}>{incidentId ? "Back to incidents" : "Open the simulation lab"}</a>
          </section>}
          {inspected && snap && runId && (
            <>
              {activeDetail?.error && <p className="notice">{activeDetail.error}</p>}
              <IncidentWorkspace key={runId + ":" + inspected.id} incident={inspected} snap={snap} runId={runId} archived={archived} events={liveEvents} historyLoading={!activeDetail} analystMode={analystMode} actor={actor} busy={busy} command={command} openHorizon={() => navigate("horizon", inspected.id)} openPlaybooks={() => navigate("playbooks", inspected.id)} />
            </>
          )}
          {selectedControls}
          {i && snap && view === "horizon" && <Horizon key={i.id} i={i} snap={snap} events={liveEvents} analystMode={analystMode} actor={actor} busy={busy} command={command} openPlaybook={() => navigate("playbooks", i.id)} onInspectForecast={(forecast) => {
            setNetworkPreview(forecast);
            window.location.hash = "#network-topology?mode=impact";
          }} />}
          {snap && view === "playbooks" && (books ? <PlaybookCatalog books={books} snap={snap} incident={i} events={liveEvents} analystMode={analystMode} actor={actor} select={choose} busy={busy} command={command} /> : <p className="panel">Loading playbooks…</p>)}
          {snap && view === "simulation-lab" && (options ? <SimulationLab key={snap.run.id} snap={snap} options={options} incident={i} analystMode={analystMode} actor={actor} select={choose} busy={busy} command={command} investigate={open} /> : <p className="panel">Loading simulation scenarios…</p>)}
          {snap && view === "crucible" && <Crucible jobId={route.crucibleJobId} onSelectJob={selectCrucibleJob} />}
          {view === "ml-analytics" && (results ? <Analytics data={results} /> : <p className="panel">{resultError || "Loading historical benchmarks…"}</p>)}
        </div>
      </main>
    </div>
  );
}
