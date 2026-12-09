import { Activity, Gauge, Monitor, Radio, TriangleAlert } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Graph, Snap, pct, title } from "./types";
import { NetworkOverview } from "./network-overview";
import { RecentIncidents } from "./incident-views";

export function Overview({
  snap,
  graph,
  open,
  showQueue,
  showGraph,
  analystMode,
}: {
  snap: Snap;
  graph: Graph | null;
  open: (id: string) => void;
  showQueue: () => void;
  showGraph: () => void;
  analystMode: boolean;
}) {
  const available = snap.devices.filter(
    (d) => d.condition > 0 && !d.policies.includes("isolate"),
  ).length;
  const active = snap.incidents.filter(
    (i) => i.case ? i.case.status !== "resolved" : i.state === "human_review" || i.lease_active,
  );
  const reviews = active.filter((i) => i.case ? i.case.status === "escalated" : i.state === "human_review").length;
  const health = Object.values(snap.services);
  const mean = health.length
    ? health.reduce((a, b) => a + b, 0) / health.length
    : 0;
  const cards = [
    {
      name: "Open incidents",
      value: active.length,
      detail: reviews + (analystMode ? " escalated to lead" : " awaiting review"),
      icon: TriangleAlert,
      tone: active.length ? "incident" : "devices",
    },
    {
      name: "Devices available",
      value: available + " / " + snap.devices.length,
      detail: "Simulated capacity",
      icon: Monitor,
      tone: "devices",
    },
    {
      name: "Mean service health",
      value: health.length ? pct(mean) : "Unavailable",
      detail: health.length + " services",
      icon: Activity,
      tone: "health",
    },
  ];
  return (
    <div className="overview">
      <div className="overview-stats">
        {cards.map((c) => (
          <section className={"stat-card stat-" + c.tone} key={c.name}>
            <span className="stat-icon">
              <c.icon aria-hidden="true" />
            </span>
            <div className="stat-main">
              <h2>{c.name}</h2>
              <strong>{c.value}</strong>
            </div>
            <small>{c.detail}</small>
          </section>
        ))}
      </div>
      <div className="overview-pair">
        <RecentIncidents snap={snap} open={open} showAll={showQueue} />
        <section className="panel">
          <div className="panelhead">
            <h2>
              <Gauge />
              Service availability
            </h2>
          </div>
          <ul className="health">
            {Object.entries(snap.services).map(([k, v]) => (
              <li key={k}>
                <span>{title(k)}</span>
                <meter
                  aria-label={title(k) + " availability"}
                  value={v}
                  min={0}
                  max={1}
                />
                <strong>{pct(v)}</strong>
              </li>
            ))}
          </ul>
        </section>
      </div>
      {graph ? (
        <NetworkOverview
          graph={graph}
          snap={snap}
          onOpen={showGraph}
        />
      ) : (
        <section className="panel">
          <p>Loading the campus network…</p>
        </section>
      )}
      <section className="panel">
        <div className="panelhead">
          <h2>
            <Radio />
            Telemetry stream
          </h2>
          <span className="subtle">5-second windows</span>
        </div>
        {snap.telemetry.length ? (
          <div className="chart">
            <ResponsiveContainer width="100%" height={170}>
              <AreaChart
                data={[...snap.telemetry].reverse()}
                margin={{ left: -20, right: 8, top: 5, bottom: 0 }}
              >
                <CartesianGrid
                  stroke="var(--line)"
                  strokeDasharray="3 4"
                  vertical={false}
                />
                <XAxis
                  dataKey="tick"
                  tick={{ fill: "var(--muted)" }}
                  minTickGap={34}
                  tickLine={false}
                  axisLine={false}
                />
                <YAxis tick={{ fill: "var(--muted)" }} tickLine={false} axisLine={false} />
                <Tooltip labelFormatter={(v) => "Window " + v} contentStyle={{ background: "var(--surface)", color: "var(--text)", borderColor: "var(--line)" }} />
                <Area
                  type="linear"
                  name="Packets / s"
                  dataKey="packets_s"
                  stroke="var(--accent)"
                  fill="var(--accent-soft)"
                  strokeWidth={2}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <p className="empty">
            Start the stream or inject a scenario to see live telemetry.
          </p>
        )}
        <small>Ingress packets per second across sampled devices</small>
      </section>
    </div>
  );
}
