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
import { Graph, Incident, Snap, pct, title } from "./types";
import { NetworkOverview } from "./topology";
import { RecentIncidents } from "./incident-views";

export function Overview({
  snap,
  graph,
  incident,
  open,
  showQueue,
  showGraph,
}: {
  snap: Snap;
  graph: Graph | null;
  incident?: Incident;
  open: (id: string) => void;
  showQueue: () => void;
  showGraph: () => void;
}) {
  const available = snap.devices.filter(
    (d) => d.condition > 0 && !d.policies.includes("isolate"),
  ).length;
  const active = snap.incidents.filter(
    (i) => i.state === "human_review" || i.lease_active,
  );
  const reviews = active.filter((i) => i.state === "human_review").length;
  const health = Object.values(snap.services);
  const mean = health.length
    ? health.reduce((a, b) => a + b, 0) / health.length
    : 0;
  const cards = [
    {
      name: "Open incidents",
      value: String(active.length).padStart(2, "0"),
      detail: reviews + " awaiting review",
      icon: TriangleAlert,
      tone: active.length ? "incident" : "devices",
    },
    {
      name: "Devices online",
      value: available + " / " + snap.devices.length,
      detail: "Simulated devices",
      icon: Monitor,
      tone: "devices",
    },
    {
      name: "Service health",
      value: pct(mean),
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
      {graph ? (
        <NetworkOverview
          graph={graph}
          snap={snap}
          incident={incident}
          onOpen={showGraph}
        />
      ) : (
        <section className="panel">
          <p>Loading the campus network…</p>
        </section>
      )}
      <RecentIncidents snap={snap} open={open} showAll={showQueue} />
      <div className="split secondary-overview">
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
                    stroke="#e5ebf2"
                    strokeDasharray="3 4"
                    vertical={false}
                  />
                  <XAxis
                    dataKey="tick"
                    minTickGap={34}
                    tickLine={false}
                    axisLine={false}
                  />
                  <YAxis tickLine={false} axisLine={false} />
                  <Tooltip labelFormatter={(v) => "Window " + v} />
                  <Area
                    type="linear"
                    name="Packets / s"
                    dataKey="packets_s"
                    stroke="#2275ce"
                    fill="#e5f1ff"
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
    </div>
  );
}
