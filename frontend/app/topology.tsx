"use client";

import {
  type CSSProperties,
  type KeyboardEvent,
  useCallback,
  useMemo,
  useState,
} from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { NetworkIcon } from "./network-icons";
import {
  type Device,
  type Graph,
  type Incident,
  type Snap,
  pct,
  title,
} from "./types";
import "./topology.css";

type Asset = Graph["nodes"][number];
type Tone = "normal" | "attention" | "risk";
type Condition = { tone: Tone; name: string };
type GraphProps = { graph: Graph; snap: Snap; incident?: Incident };
type Point = { x: number; y: number };
type FlowCard = Node<
  {
    label: string;
    icon: string;
    condition: Condition;
    focal: boolean;
    selected: boolean;
  },
  "asset"
>;
type InspectorTab = "Overview" | "Dependencies" | "Incidents";

const names: Record<string, string> = {
  backbone: "Campus backbone",
  medical_monitor: "Medical monitoring",
  video_monitor: "Video monitoring",
  entry_control: "Entry control",
  climate: "Climate control",
  sensor: "Medical sensor",
  care_console: "Care console",
  reader: "Lobby reader",
  lock: "Smart lock",
  temp: "Thermometer",
  air: "Air sensor",
  gateway: "East gateway",
  standby: "West gateway",
  light: "Smart light",
  lighting: "Lighting service",
  security_console: "Security console",
  camera: "CCTV camera",
};
const label = (id: string) => names[id] ?? title(id);
const toneLabels: Record<Tone, string> = {
  normal: "Normal",
  attention: "Attention",
  risk: "At risk",
};
const positions: Record<string, [number, number]> = {
  sensor: [0, 7],
  care_console: [0, 103],
  medical_monitor: [177, 62],
  gateway: [354, 0],
  standby: [532, 0],
  backbone: [355, 149],
  temp: [720, 55],
  air: [720, 136],
  climate: [534, 82],
  lighting: [540, 208],
  light: [720, 218],
  video_monitor: [174, 224],
  camera: [0, 224],
  security_console: [352, 343],
  entry_control: [531, 330],
  lock: [720, 309],
  reader: [720, 391],
};
// The preview shows three real backbone branches, each with its device or service neighbors.
const preview: Record<string, [number, number]> = {
  backbone: [480, 31],
  medical_monitor: [160, 111],
  entry_control: [480, 111],
  climate: [800, 111],
  sensor: [77, 193],
  care_console: [243, 193],
  lock: [397, 193],
  reader: [563, 193],
  temp: [717, 193],
  air: [883, 193],
};
const sides = [Position.Left, Position.Right, Position.Top, Position.Bottom];

function condition(asset: Asset, snap: Snap): Condition {
  if (asset.type === "service") {
    const health = snap.services[asset.id];
    if (health === undefined)
      return { tone: "attention", name: "Awaiting probe" };
    if (!health || health < (asset.threshold ?? 0))
      return {
        tone: "risk",
        name: !health ? "Unavailable" : "Below service floor",
      };
    if (health < 1) return { tone: "attention", name: "Reduced capacity" };
  } else {
    const device = snap.devices.find((d) => d.id === asset.id);
    if (!device) return { tone: "attention", name: "Awaiting device" };
    if (device.policies.includes("isolate") || device.condition === 0)
      return {
        tone: "risk",
        name: device.condition === 0 ? "Unavailable" : "Isolated",
      };
    const review = snap.incidents.find(
      (i) => i.device === asset.id && i.state === "human_review",
    );
    if (review)
      return {
        tone: ["Critical", "High"].includes(review.priority.level)
          ? "risk"
          : "attention",
        name: "Human review",
      };
    if (device.policies.some((action) => action !== "monitor"))
      return { tone: "attention", name: "Containment active" };
    if (device.condition < 1)
      return { tone: "attention", name: "Reduced capacity" };
  }
  return { tone: "normal", name: "Normal" };
}

function direct(graph: Graph, id: string, upstream: boolean) {
  return graph.edges
    .filter((edge) => (upstream ? edge.target : edge.source) === id)
    .map((edge) => ({
      id: upstream ? edge.source : edge.target,
      redundant: edge.redundant,
    }));
}

function Dot({ value }: { value: Condition }) {
  return <span className={"net-dot net-" + value.tone} title={value.name} />;
}

function AssetButtons({
  entries,
  onSelect,
}: {
  entries: { id: string; redundant: boolean }[];
  onSelect: (id: string) => void;
}) {
  return (
    <ul className="net-related">
      {entries.map(({ id, redundant }) => (
        <li key={id}>
          <button type="button" onClick={() => onSelect(id)}>
            <NetworkIcon name={id} size={16} />
            <span>{label(id)}</span>
            {redundant && <small>Redundant</small>}
          </button>
        </li>
      ))}
    </ul>
  );
}

export function NetworkOverview({
  graph,
  snap,
  incident,
  onOpen,
}: GraphProps & { onOpen: () => void }) {
  const [mode, setMode] = useState<"Topology" | "Dependencies">("Topology");
  const [focus, setFocus] = useState(incident?.device ?? "backbone");
  const displayed = Object.keys(preview).flatMap((id) => {
    const asset = graph.nodes.find((node) => node.id === id);
    return asset ? [asset] : [];
  });
  const asset = graph.nodes.find((n) => n.id === focus) ?? graph.nodes[0];
  const choose = (id: string) => {
    setFocus(id);
    setMode("Dependencies");
  };
  return (
    <section className="net-overview net-surface" aria-label="Network overview">
      <div className="net-panel-head">
        <div className="net-heading">
          <NetworkIcon name="network" size={24} />
          <div>
            <h2>Network overview</h2>
            <p>Connected devices and service dependencies</p>
          </div>
        </div>
        <div className="net-panel-actions">
          <div className="net-segment" aria-label="Network view">
            {(["Topology", "Dependencies"] as const).map((v) => (
              <button
                type="button"
                key={v}
                aria-pressed={mode === v}
                onClick={() => setMode(v)}
              >
                {v}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="net-icon-button"
            onClick={onOpen}
            aria-label="Open full network topology"
            title="Open full network topology"
          >
            <NetworkIcon name="expand" size={17} />
          </button>
        </div>
      </div>
      {mode === "Topology" ? (
        <div
          className="net-preview-scroll"
          tabIndex={0}
          role="region"
          aria-label="Network diagram"
        >
          <div
            className="net-preview"
            role="group"
            aria-label="Medical monitoring, entry control and climate control dependencies"
          >
            <svg
              className="net-preview-lines"
              viewBox="0 0 960 225"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              {graph.edges
                .filter((e) => preview[e.source] && preview[e.target])
                .map((e) => {
                  const [ax, ay] = preview[e.source];
                  const [bx, by] = preview[e.target];
                  const offset = by > ay ? 22 : -22;
                  const start = ay + offset;
                  const end = by - offset;
                  const mid = (start + end) / 2;
                  return (
                    <g key={e.source + "-" + e.target}>
                      <path
                        d={`M ${ax} ${start} C ${ax} ${mid + 5} ${ax} ${mid} ${ax + (bx - ax) * 0.13} ${mid} H ${bx - (bx - ax) * 0.13} Q ${bx} ${mid} ${bx} ${end}`}
                        strokeDasharray={e.redundant ? "4 3" : undefined}
                      />
                      <circle cx={bx} cy={end} r="2.4" />
                    </g>
                  );
                })}
            </svg>
            {displayed.map((a) => {
              const [x, y] = preview[a.id];
              const state = condition(a, snap);
              return (
                <button
                  type="button"
                  key={a.id}
                  className={`net-preview-card net-${state.tone} ${a.id === "backbone" ? "net-focal" : ""} ${y === 111 ? "net-branch" : ""}`}
                  style={
                    {
                      "--node-x": x / 9.6 + "%",
                      "--node-y": y / 2.25 + "%",
                      gridArea: a.id,
                    } as CSSProperties
                  }
                  aria-label={
                    label(a.id) + ", " + state.name + ". View dependencies"
                  }
                  onClick={() => choose(a.id)}
                >
                  <NetworkIcon name={a.id} size={22} />
                  <span>
                    {label(a.id)}
                    {(a.id === "backbone" || y === 111) && (
                      <small>
                        {a.id === "backbone"
                          ? direct(graph, a.id, true).length + " gateway paths"
                          : "Service"}
                      </small>
                    )}
                  </span>
                  <Dot value={state} />
                </button>
              );
            })}
          </div>
        </div>
      ) : (
        asset && (
          <div className="net-dependency-view">
            <label>
              Selected asset
              <select
                value={asset.id}
                onChange={(e) => setFocus(e.target.value)}
              >
                {graph.nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {label(n.id)}
                  </option>
                ))}
              </select>
            </label>
            <div>
              <h3>Depends on</h3>
              {direct(graph, asset.id, true).length ? (
                <AssetButtons
                  entries={direct(graph, asset.id, true)}
                  onSelect={choose}
                />
              ) : (
                <p>No upstream dependency</p>
              )}
            </div>
            <div>
              <h3>Feeds</h3>
              {direct(graph, asset.id, false).length ? (
                <AssetButtons
                  entries={direct(graph, asset.id, false)}
                  onSelect={choose}
                />
              ) : (
                <p>No downstream service</p>
              )}
            </div>
          </div>
        )
      )}
    </section>
  );
}

function NodeCard({ data }: NodeProps<FlowCard>) {
  return (
    <div
      className={`net-flow-card net-${data.condition.tone} ${data.focal ? "net-focal" : ""} ${data.selected ? "net-selected" : ""}`}
    >
      {sides.map((side) => (
        <span key={side}>
          <Handle id={side + "-source"} type="source" position={side} />
          <Handle id={side + "-target"} type="target" position={side} />
        </span>
      ))}
      <NetworkIcon name={data.icon} />
      <span>{data.label}</span>
      <Dot value={data.condition} />
    </div>
  );
}
const nodeTypes = { asset: NodeCard };

function handles(start: Point, end: Point) {
  const dx = end.x - start.x,
    dy = end.y - start.y;
  const horizontal = Math.abs(dx) >= 1.4 * Math.abs(dy);
  const out = horizontal
    ? dx > 0
      ? Position.Right
      : Position.Left
    : dy > 0
      ? Position.Bottom
      : Position.Top;
  const into = horizontal
    ? dx > 0
      ? Position.Left
      : Position.Right
    : dy > 0
      ? Position.Top
      : Position.Bottom;
  return { sourceHandle: out + "-source", targetHandle: into + "-target" };
}

function Inspector({
  asset,
  graph,
  snap,
  device,
  tab,
  setTab,
  onSelect,
  onClose,
  onInvestigate,
}: {
  asset: Asset;
  graph: Graph;
  snap: Snap;
  device?: Device;
  tab: InspectorTab;
  setTab: (t: InspectorTab) => void;
  onSelect: (id: string) => void;
  onClose: () => void;
  onInvestigate?: (id: string) => void;
}) {
  const state = condition(asset, snap),
    upstream = direct(graph, asset.id, true),
    downstream = direct(graph, asset.id, false);
  const related = snap.incidents.filter(
    (i) => i.device === asset.id || i.priority.downstream.includes(asset.id),
  );
  const foresightIncident = snap.incidents.find(
    (i) => i.device === asset.id && i.foresight_plan,
  );
  const forecast60 = foresightIncident?.foresight_plan?.predicted["60"];
  const latest = snap.telemetry.find((s) => s.device === asset.id);
  const fields: [string, string][] = [
    ["Status", state.name],
    ["Asset type", device?.category ?? "Service"],
    ...(device
      ? ([
          ["Capacity", pct(device.condition)],
          ["Policies", device.policies.map(title).join(", ") || "None"],
          [
            "Last observed",
            latest ? latest.time.slice(11, 19) + " UTC" : "No recent sample",
          ],
        ] as [string, string][])
      : ([
          [
            "Health",
            snap.services[asset.id] === undefined
              ? "Pending"
              : pct(snap.services[asset.id]),
          ],
          ["Service floor", pct(asset.threshold ?? 0)],
        ] as [string, string][])),
  ];
  return (
    <section className="net-inspector" aria-label="Selected asset">
      <div className="net-inspector-title">
        <span className="net-inspector-icon">
          <NetworkIcon name={asset.id} size={25} />
        </span>
        <div>
          <h3>{label(asset.id)}</h3>
          <small>
            {asset.critical ? "Critical " : ""}
            {asset.type}
          </small>
        </div>
        <button
          type="button"
          className="net-icon-button"
          onClick={onClose}
          aria-label="Close asset details"
        >
          <NetworkIcon name="close" size={15} />
        </button>
      </div>
      <div className="net-tabs">
        {(["Overview", "Dependencies", "Incidents"] as const).map((t) => (
          <button
            type="button"
            key={t}
            aria-pressed={tab === t}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      {tab === "Overview" && (
        <>
          <dl className="net-facts">
            {fields.map(([field, value]) => (
              <div key={field}>
                <dt>{field}</dt>
                <dd>
                  {field === "Status" && <Dot value={state} />} {value}
                </dd>
              </div>
            ))}
          </dl>
          <h4>
            Connected assets <span>{upstream.length + downstream.length}</span>
          </h4>
          <AssetButtons
            entries={[...upstream, ...downstream]}
            onSelect={onSelect}
          />
          {foresightIncident && forecast60 && (
            <section className="net-forecast" aria-label="Foresight service forecast">
              <h4>Foresight · 60 second horizon</h4>
              <p>
                {foresightIncident.joint_group
                  ? "Joint response " + foresightIncident.joint_group
                  : "Selected action " + title(foresightIncident.foresight_plan!.selected_action)}
              </p>
              <ul>
                {Object.entries(forecast60.services).map(([service, value]) => (
                  <li key={service}>
                    <span>{label(service)}</span>
                    <strong>{pct(value.predicted)}</strong>
                    <small>{pct(value.lower_90)}–{pct(value.upper_90)}</small>
                  </li>
                ))}
              </ul>
              {foresightIncident.temporal_verification && (
                <small className="net-forecast-verification">
                  Independent verification {foresightIncident.temporal_verification.verified ? "passed" : "failed"}
                  {foresightIncident.temporal_verification.prediction_disagreement
                    ? " · prediction disagreement"
                    : ""}
                </small>
              )}
            </section>
          )}
        </>
      )}
      {tab === "Dependencies" && (
        <>
          <h4>Upstream dependencies</h4>
          {upstream.length ? (
            <AssetButtons entries={upstream} onSelect={onSelect} />
          ) : (
            <p>No upstream dependency.</p>
          )}
          <h4>Downstream services</h4>
          {downstream.length ? (
            <AssetButtons entries={downstream} onSelect={onSelect} />
          ) : (
            <p>No downstream service.</p>
          )}
        </>
      )}
      {tab === "Incidents" && (
        <>
          <h4>
            Related incidents <span>{related.length}</span>
          </h4>
          {related.length ? (
            <ul className="net-inspector-incidents">
              {related.map((i) => (
                <li key={i.id}>
                  {onInvestigate ? (
                    <button type="button" onClick={() => onInvestigate(i.id)}>
                      {i.id}
                    </button>
                  ) : (
                    <strong>{i.id}</strong>
                  )}
                  <small>
                    {i.priority.level} · {title(i.state)}
                  </small>
                </li>
              ))}
            </ul>
          ) : (
            <p>No related incidents in this run.</p>
          )}
        </>
      )}
      {tab !== "Incidents" && related.length > 0 && onInvestigate && (
        <button
          type="button"
          className="net-investigate"
          onClick={() => onInvestigate(related[0].id)}
        >
          Investigate incident
        </button>
      )}
    </section>
  );
}

export function Topology({
  graph,
  snap,
  incident,
  onInvestigate,
}: GraphProps & { onInvestigate?: (id: string) => void }) {
  const [focus, setFocus] = useState<string | null>(
    incident?.device ?? "sensor",
  );
  const [tab, setTab] = useState<InspectorTab>("Overview");
  const [category, setCategory] = useState("All assets");
  const [status, setStatus] = useState("All statuses");
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState(false);
  const focusAsset = graph.nodes.find((n) => n.id === focus);
  const choose = useCallback((id: string) => {
    setFocus(id);
    setTab("Overview");
  }, []);
  const { nodes, edges } = useMemo(() => {
    const lower = query.toLowerCase().trim();
    const nodes: FlowCard[] = graph.nodes.flatMap((asset, index) => {
      const state = condition(asset, snap);
      if (
        (category === "Devices" && asset.type !== "device") ||
        (category === "Services" && asset.type !== "service") ||
        (category === "Critical assets" && !asset.critical)
      )
        return [];
      if (status !== "All statuses" && toneLabels[state.tone] !== status)
        return [];
      if (
        lower &&
        ![asset.id, label(asset.id), asset.category].some((s) =>
          s?.toLowerCase().includes(lower),
        )
      )
        return [];
      const [x, y] = positions[asset.id] ?? [
        (index % 5) * 180,
        480 + Math.floor(index / 5) * 72,
      ];
      return [
        {
          id: asset.id,
          type: "asset" as const,
          position: { x, y },
          ariaLabel: label(asset.id) + ", " + state.name,
          ariaRole: "button",
          domAttributes: {
            "aria-pressed": focus === asset.id,
            onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                choose(asset.id);
              }
            },
          },
          data: {
            icon: asset.id,
            label: label(asset.id),
            condition: state,
            focal: asset.id === "backbone",
            selected: focus === asset.id,
          },
        },
      ];
    });
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const edges = graph.edges.flatMap((e) => {
      const from = byId.get(e.source),
        to = byId.get(e.target);
      if (!from || !to) return [];
      const emphasis = focus === e.source || focus === e.target;
      const stroke = emphasis ? "#5689b8" : "#a7b9cc";
      return [
        {
          id: e.source + "-" + e.target,
          source: e.source,
          target: e.target,
          ...handles(from.position, to.position),
          type: "smoothstep",
          pathOptions: { borderRadius: 13, offset: 12 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            width: 9,
            height: 9,
            color: stroke,
          },
          style: {
            stroke,
            strokeWidth: emphasis ? 1.7 : 1.25,
            strokeDasharray: e.redundant ? "5 4" : undefined,
          },
        },
      ];
    });
    return { nodes, edges };
  }, [category, status, query, graph, snap, focus, choose]);
  const serviceValues = Object.values(snap.services);
  const risk = graph.nodes.filter(
    (n) => condition(n, snap).tone === "risk",
  ).length;
  const metrics = [
    ["devices", "Total devices", snap.devices.length],
    [
      "services",
      "Critical services",
      graph.nodes.filter((n) => n.type === "service" && n.critical).length,
    ],
    ["warning", "At risk", risk],
    [
      "sensor",
      "Service health",
      serviceValues.length
        ? pct(serviceValues.reduce((a, b) => a + b, 0) / serviceValues.length)
        : "Pending",
    ],
  ] as const;
  const visibleFocus = focusAsset && nodes.some((n) => n.id === focusAsset.id);
  const navigateToAsset = (id: string) => {
    setCategory("All assets");
    setStatus("All statuses");
    setQuery("");
    choose(id);
  };
  return (
    <div className="net-workspace">
      <div className="net-metrics">
        {metrics.map(([icon, name, value]) => (
          <div className="net-metric" key={name}>
            <span
              className={
                icon === "warning" && risk > 0
                  ? "net-metric-icon net-risk"
                  : "net-metric-icon"
              }
            >
              <NetworkIcon name={icon} size={22} />
            </span>
            <div>
              <small>{name}</small>
              <strong>{value}</strong>
            </div>
          </div>
        ))}
      </div>
      <div
        className={`net-map-shell net-surface ${expanded ? "net-map-expanded" : ""}`}
      >
        <div className="net-toolbar">
          <label>
            Category
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              {["All assets", "Devices", "Services", "Critical assets"].map(
                (v) => (
                  <option key={v}>{v}</option>
                ),
              )}
            </select>
          </label>
          <label>
            Status
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              {["All statuses", ...Object.values(toneLabels)].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label className="net-search">
            <NetworkIcon name="search" size={16} />
            <input
              aria-label="Search topology"
              placeholder="Search device or service…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <button
            type="button"
            className="net-icon-button"
            aria-label={expanded ? "Restore topology size" : "Expand topology"}
            aria-pressed={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            <NetworkIcon name={expanded ? "close" : "expand"} size={18} />
          </button>
        </div>
        <div
          className={`net-map-body ${visibleFocus ? "net-has-inspector" : ""}`}
        >
          <div className="net-canvas">
            {nodes.length ? (
              <ReactFlow
                key={nodes.map((n) => n.id).join(":")}
                nodeTypes={nodeTypes}
                nodes={nodes}
                edges={edges}
                fitView
                fitViewOptions={{ padding: 0.11, maxZoom: 1.45 }}
                nodesDraggable={false}
                nodesConnectable={false}
                deleteKeyCode={null}
                minZoom={0.24}
                maxZoom={2.4}
                onNodeClick={(_, n) => choose(n.id)}
                ariaLabelConfig={{
                  "node.a11yDescription.default":
                    "Press Enter or Space to inspect this asset.",
                }}
              >
                <Background color="#dce6f0" gap={20} size={0.75} />
                <Controls showInteractive={false} />
              </ReactFlow>
            ) : (
              <p className="net-empty">No assets match these filters.</p>
            )}
            <div className="net-legend" aria-label="Node status">
              {(["normal", "attention", "risk"] as const).map((tone) => (
                <span key={tone}>
                  <Dot value={{ tone, name: toneLabels[tone] }} />
                  {toneLabels[tone]}
                </span>
              ))}
              <span className="net-dashed-key">Redundant path</span>
            </div>
          </div>
          {visibleFocus && (
            <Inspector
              asset={focusAsset}
              graph={graph}
              snap={snap}
              device={snap.devices.find((d) => d.id === focus)}
              tab={tab}
              setTab={setTab}
              onSelect={navigateToAsset}
              onClose={() => setFocus(null)}
              onInvestigate={onInvestigate}
            />
          )}
        </div>
      </div>
    </div>
  );
}
