"use client";

import { type KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUpRight, ChevronDown, ChevronRight, Focus, Layers3, Maximize, Minus, Network, Plus, ScanSearch, Shrink, Waves,
} from "lucide-react";
import {
  Background, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, useViewport,
  type Edge, type Node, type NodeProps,
} from "@xyflow/react";
import { NetworkIcon } from "./network-icons";
import { NetworkInspector } from "./network-inspector";
import { AssetInventory } from "./operations-views";
import {
  type Asset, type AssetState, type ImpactForecast, type Link, type NetworkMode,
  assetName, assetState, linkId, networkModes, networkPaths, openIncident, recordedForecasts, stateLabels, tracePaths, zoneFor, zones,
} from "./network-model";
import { type Graph, type HorizonSeconds, type Incident, type Snap, horizonSeconds, pct, title } from "./types";
import "./topology.css";

type Point = { x: number; y: number };
type ZonePanel = { id: string; name: string; count: number; position: Point; width: number; height: number; collapsed: boolean };
type AssetNode = Node<{
  name: string;
  icon: string;
  subtitle: string;
  state: AssetState;
  forecast?: number;
  belowFloor: boolean;
  caseCount: number;
  focused: boolean;
  relation: "upstream" | "downstream" | "dimmed" | null;
  planned: boolean;
}, "asset">;
type ZoneNode = Node<{
  name: string;
  count: number;
  collapsed: boolean;
  toggle: () => void;
}, "zone">;
type ExplorerNode = AssetNode | ZoneNode;

const assetWidth = 159;
const assetHeight = 50;
const rowGap = 16;
const modeIcons = { Topology: Network, "Service Dependencies": Layers3, "Response Impact": Waves };
const fitOptions = { padding: 0.12, maxZoom: 1.08 };

function zoneLayout(assets: Asset[], collapsed: ReadonlySet<string>, narrow: boolean) {
  const panels: ZonePanel[] = [];
  const positions = new Map<string, Point>();
  const columns = narrow ? 2 : 3;
  const columnWidth = narrow ? 180 : 231;
  const gap = 16;
  const width = columnWidth * columns + gap * (columns - 1);
  const core = zones[0];
  const coreAssets = assets.filter((asset) => zoneFor(asset.id).id === core.id);
  const isCoreCollapsed = collapsed.has(core.id);
  let top = 0;

  if (coreAssets.length) {
    const inputs = coreAssets.filter((asset) => asset.id !== "backbone");
    const backbone = coreAssets.find((asset) => asset.id === "backbone");
    const height = isCoreCollapsed ? 44 : inputs.length && backbone ? 174 : 108;
    panels.push({ id: core.id, name: core.name, count: coreAssets.length, position: { x: 0, y: 0 }, width, height, collapsed: isCoreCollapsed });
    if (!isCoreCollapsed) {
      inputs.forEach((asset, index) => positions.set(asset.id, {
        x: width * ((index + 0.5) / inputs.length) - assetWidth / 2,
        y: 43,
      }));
      if (backbone) positions.set(backbone.id, { x: (width - assetWidth) / 2, y: inputs.length ? 112 : 43 });
    }
    top = height + gap;
  }

  const groups = zones.slice(1).map((zone) => ({
    zone, members: assets.filter((asset) => zoneFor(asset.id).id === zone.id),
  })).filter(({ members }) => members.length > 0);
  if (narrow) groups.sort((a, b) => b.members.length - a.members.length);

  for (let offset = 0; offset < groups.length; offset += columns) {
    const stack = groups.slice(offset, offset + columns);
    let tallest = 0;
    stack.forEach(({ zone, members }, column) => {
      const isCollapsed = collapsed.has(zone.id);
      const height = isCollapsed ? 44 : 51 + members.length * (assetHeight + 8);
      const x = column * (columnWidth + gap);
      panels.push({ id: zone.id, name: zone.name, count: members.length, position: { x, y: top }, width: columnWidth, height, collapsed: isCollapsed });
      if (!isCollapsed) {
        members.forEach((asset, index) => positions.set(asset.id, {
          x: x + (columnWidth - assetWidth) / 2, y: top + 42 + index * (assetHeight + 8),
        }));
      }
      tallest = Math.max(tallest, height);
    });
    top += tallest + gap;
  }
  return { panels, positions };
}

// The model supplies providers before their consumers. A filter keeps those columns.
function dependencyLayout(graph: Graph, assets: Asset[]) {
  const ranks = new Map<string, number>();
  for (const asset of graph.nodes) {
    const parents = graph.edges.filter((edge) => edge.target === asset.id);
    ranks.set(asset.id, Math.max(0, ...parents.map((edge) => (ranks.get(edge.source) ?? 0) + 1)));
  }
  const ordered = [...assets].sort((a, b) => zones.indexOf(zoneFor(a.id)) - zones.indexOf(zoneFor(b.id)));
  const columns = new Map<number, Asset[]>();
  for (const asset of ordered) {
    const rank = ranks.get(asset.id) ?? 0;
    const column = columns.get(rank);
    if (column) column.push(asset);
    else columns.set(rank, [asset]);
  }
  const height = Math.max(1, ...[...columns.values()].map((column) => column.length));
  const positions = new Map<string, Point>();
  [...columns.entries()].sort(([a], [b]) => a - b).forEach(([, column], index) => {
    column.forEach((asset, row) => {
      const centered = row + (height - column.length) / 2;
      const providerRows = column.length === 1 ? graph.edges.flatMap((edge) => {
        const provider = positions.get(edge.source);
        return edge.target === asset.id && provider ? [provider.y] : [];
      }) : [];
      const y = providerRows.length
        ? providerRows.reduce((sum, position) => sum + position, 0) / providerRows.length
        : centered * (assetHeight + rowGap);
      positions.set(asset.id, { x: index * (assetWidth + 55), y });
    });
  });
  return { panels: [] as ZonePanel[], positions };
}

function AssetMarker({ data }: NodeProps<AssetNode>) {
  return (
    <div
      className="nx-asset"
      data-relation={data.relation ?? undefined}
      data-selected={data.focused}
      data-plan-target={data.planned}
      title={data.name + " · " + data.state.label}
    >
      <Handle type="target" position={Position.Left} id="left" />
      <Handle type="target" position={Position.Top} id="top" />
      <span className="nx-asset-icon"><NetworkIcon name={data.icon} size={17} /></span>
      <span className="nx-asset-text">
        <strong>{data.name}</strong>
        <span className="nx-asset-caption">
          {data.subtitle}
          {data.forecast !== undefined && <span className="nx-forecast-chip" data-below-floor={data.belowFloor}>Forecast {pct(data.forecast)}</span>}
        </span>
      </span>
      <span className="nx-asset-indicators">
        <span className="nx-dot" data-tone={data.state.tone} aria-label={data.state.label} />
        {data.caseCount > 0 && <span title={data.caseCount + " open incidents"}>{data.caseCount}</span>}
      </span>
      <Handle type="source" position={Position.Right} id="right" />
      <Handle type="source" position={Position.Bottom} id="bottom" />
    </div>
  );
}

function ZoneFrame({ data }: NodeProps<ZoneNode>) {
  return (
    <div className="nx-zone" data-collapsed={data.collapsed}>
      <button className="nx-zone-toggle nopan" onClick={data.toggle} type="button"
        aria-label={(data.collapsed ? "Expand " : "Collapse ") + data.name + " zone"} aria-expanded={!data.collapsed}>
        {data.collapsed ? <ChevronRight size={15} /> : <ChevronDown size={15} />}
        <strong>{data.name}</strong>
        <span>{data.count} {data.count === 1 ? "asset" : "assets"}</span>
      </button>
    </div>
  );
}

const nodeTypes = { asset: AssetMarker, zone: ZoneFrame };

function MapControls({ full, toggleFullscreen }: { full: boolean; toggleFullscreen: () => void }) {
  const { zoomIn, zoomOut, fitView } = useReactFlow();
  const { zoom } = useViewport();
  return (
    <div className="nx-map-controls" role="group" aria-label="Map controls">
      <button type="button" className="nx-map-button" aria-label="Zoom in" title="Zoom in" onClick={() => void zoomIn()}><Plus size={15} /></button>
      <output aria-label="Map zoom">{Math.round(zoom * 100)}%</output>
      <button type="button" className="nx-map-button" aria-label="Zoom out" title="Zoom out" onClick={() => void zoomOut()}><Minus size={15} /></button>
      <button type="button" className="nx-map-button" aria-label="Fit to view" title="Fit to view" onClick={() => void fitView(fitOptions)}><Focus size={15} /></button>
      <button type="button" className="nx-map-button" aria-label={full ? "Exit fullscreen" : "Fullscreen"} title={full ? "Exit fullscreen" : "Fullscreen"} onClick={toggleFullscreen}>
        {full ? <Shrink size={15} /> : <Maximize size={15} />}
      </button>
    </div>
  );
}

function LinkLegend({ mode, focused, activeForecast }: { mode: NetworkMode; focused: boolean; activeForecast: boolean }) {
  return (
    <div className="nx-legend" aria-label="Map legend">
      {mode === "Topology" ? <><span><i className="nx-key is-alternate" /> Redundant gateway path</span><span>Zones group assets by function.</span></> : (
        <>
          <span><i className="nx-key is-arrow" /> Provider → dependent service</span>
          <span><i className="nx-key is-alternate" /> Redundant input</span>
        </>
      )}
      {focused && <><span><i className="nx-key is-upstream" /> Upstream</span><span><i className="nx-key is-downstream" /> Downstream</span></>}
      {activeForecast && <span><i className="nx-key is-plan" /> Plan path</span>}
    </div>
  );
}

export function NetworkExplorer({ graph, snap, incident, initialImpact, preview, onInvestigate, onHorizon }: {
  graph: Graph;
  snap: Snap;
  incident?: Incident;
  initialImpact: boolean;
  preview: ImpactForecast | null;
  onInvestigate: (id: string) => void;
  onHorizon: (id?: string) => void;
}) {
  const [mode, setMode] = useState<NetworkMode>(initialImpact ? "Response Impact" : "Topology");
  const [focus, setFocus] = useState(() => {
    const forecastDevice = initialImpact && preview?.runId === snap.run.id
      ? snap.incidents.find((row) => Object.hasOwn(preview.actions, row.id))?.device : undefined;
    return graph.edges.find((edge) => edge.source === forecastDevice)?.target
      ?? graph.nodes.find((node) => node.id === "backbone")?.id ?? graph.nodes[0]?.id ?? "";
  });
  const [search, setSearch] = useState("");
  const [zoneFilter, setZoneFilter] = useState("");
  const [assetFilter, setAssetFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [forecastId, setForecastId] = useState("");
  const [horizon, setHorizon] = useState<HorizonSeconds>("60");
  const [narrow, setNarrow] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [fallbackFullscreen, setFallbackFullscreen] = useState(false);
  const workbench = useRef<HTMLDivElement>(null);
  const inspector = useRef<HTMLElement>(null);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 680px)");
    const change = () => setNarrow(media.matches);
    change();
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  useEffect(() => {
    const change = () => setFullscreen(document.fullscreenElement === workbench.current);
    document.addEventListener("fullscreenchange", change);
    return () => document.removeEventListener("fullscreenchange", change);
  }, []);
  useEffect(() => {
    if (!fallbackFullscreen) return;
    const oldOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") setFallbackFullscreen(false);
    };
    document.addEventListener("keydown", escape);
    return () => {
      document.body.style.overflow = oldOverflow;
      document.removeEventListener("keydown", escape);
    };
  }, [fallbackFullscreen]);

  const toggleFullscreen = async () => {
    const element = workbench.current;
    if (!element) return;
    if (fallbackFullscreen) return setFallbackFullscreen(false);
    if (document.fullscreenElement === element) return void document.exitFullscreen();
    try {
      await element.requestFullscreen();
    } catch {
      setFallbackFullscreen(true);
    }
  };

  const toggleZone = useCallback((id: string) => {
    setCollapsed((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const paths = useMemo(() => networkPaths(graph), [graph]);
  const deviceById = useMemo(() => new Map(snap.devices.map((device) => [device.id, device])), [snap.devices]);
  const openCases = useMemo(() => snap.incidents.filter(openIncident), [snap.incidents]);
  const stateById = useMemo(() => new Map(graph.nodes.map((asset) => [
    asset.id, assetState(asset, deviceById.get(asset.id), snap.services[asset.id], openCases.filter((row) => row.device === asset.id)),
  ])), [graph.nodes, deviceById, snap.services, openCases]);
  const forecasts = useMemo(() => {
    const saved = recordedForecasts(snap);
    return preview?.runId === snap.run.id ? [preview, ...saved] : saved;
  }, [snap, preview]);
  const forecast = mode === "Response Impact" ? forecasts.find((plan) => plan.id === forecastId) ?? forecasts[0] : undefined;
  const planIncidentIds = Object.keys(forecast?.actions ?? {});
  const planDevices = snap.incidents.filter((row) => planIncidentIds.includes(row.id)).map((row) => row.device);
  const planPaths = tracePaths(graph.edges, planDevices, "downstream");
  const estimates = forecast?.predicted[horizon]?.services;

  const logicalLinks = mode === "Topology" ? paths : graph.edges;
  const upstream = tracePaths(logicalLinks, focus ? [focus] : [], "upstream");
  const downstream = tracePaths(logicalLinks, focus ? [focus] : [], "downstream");
  const modelAssets = graph.nodes.filter((asset) => mode !== "Topology" || asset.type === "device" || asset.id === "backbone");
  const term = search.trim().toLowerCase();
  const matches = modelAssets.filter((asset) =>
    (!zoneFilter || zoneFor(asset.id).id === zoneFilter) &&
    (!assetFilter || (assetFilter === "critical" ? asset.critical : asset.type === assetFilter)) &&
    (!statusFilter || stateById.get(asset.id)?.tone === statusFilter) &&
    (!term || [asset.id, assetName(asset.id, deviceById.get(asset.id)), asset.category ?? "", zoneFor(asset.id).name]
      .some((value) => value.toLowerCase().includes(term))),
  );
  const isFiltered = Boolean(term || zoneFilter || assetFilter || statusFilter);
  const layout = mode === "Topology"
    ? zoneLayout(matches, collapsed, narrow)
    : dependencyLayout(graph, matches);

  const nodes: ExplorerNode[] = [
    ...layout.panels.map<ZoneNode>((zone) => ({
      id: "zone-" + zone.id, type: "zone", position: zone.position,
      style: { width: zone.width, height: zone.height }, selectable: false, focusable: false, zIndex: -1,
      data: { name: zone.name, count: zone.count, collapsed: zone.collapsed, toggle: () => toggleZone(zone.id) },
    })),
    ...matches.flatMap<AssetNode>((asset) => {
      const position = layout.positions.get(asset.id);
      const state = stateById.get(asset.id);
      if (!position || !state) return [];
      const name = assetName(asset.id, deviceById.get(asset.id));
      const readback = snap.services[asset.id];
      const estimate = estimates?.[asset.id];
      const subtitle = asset.type === "service" ? (readback === undefined ? "Current unavailable" : "Current " + pct(readback))
        : asset.category ?? "Device";
      const related = focus !== asset.id && (upstream.nodes.has(asset.id) ? "upstream" : downstream.nodes.has(asset.id) ? "downstream" : null);
      return [{
        id: asset.id, type: "asset", position, style: { width: assetWidth, height: assetHeight },
        ariaRole: "button", ariaLabel: name + ", " + state.label, selectable: false, zIndex: 3,
        domAttributes: {
          "aria-pressed": focus === asset.id,
          onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setFocus(asset.id);
            }
          },
        },
        data: {
          name, icon: asset.id, subtitle, state, forecast: estimate?.predicted,
          belowFloor: estimate ? estimate.predicted < estimate.service_floor : false,
          focused: focus === asset.id,
          relation: related || (focus && focus !== asset.id && layout.positions.has(focus) ? "dimmed" : null),
          planned: planDevices.includes(asset.id),
          caseCount: openCases.filter((row) => row.device === asset.id).length,
        },
      }];
    }),
  ];

  const edges: Edge[] = logicalLinks.flatMap((link) => {
    if (!layout.positions.has(link.source) || !layout.positions.has(link.target)) return [];
    const id = linkId(link);
    const relation = upstream.paths.has(id) ? "upstream" : downstream.paths.has(id) ? "downstream" : planPaths.paths.has(id) ? "plan" : "standard";
    const color = "var(--nx-" + relation + ")";
    const network = mode === "Topology";
    return [{
      id, source: link.source, target: link.target,
      type: network ? "straight" : "default",
      sourceHandle: network ? "bottom" : "right", targetHandle: network ? "top" : "left",
      ariaLabel: assetName(link.source) + " to " + assetName(link.target) + (link.redundant ? ", redundant " : ", ") + (network ? "modeled path" : "dependency"),
      className: "nx-edge-" + relation + (link.redundant ? " nx-edge-redundant" : ""),
      style: { stroke: color, strokeWidth: relation === "standard" ? 1.15 : 2, strokeDasharray: link.redundant ? "5 4" : undefined },
      zIndex: relation === "standard" ? 1 : 2, selectable: false, focusable: false,
      markerEnd: network ? undefined : { type: MarkerType.ArrowClosed, color, width: 13, height: 13 },
    }];
  });

  const selected = graph.nodes.find((asset) => asset.id === focus);
  const isFull = fullscreen || fallbackFullscreen;
  const layoutKey = [mode, narrow, ...layout.panels.map((panel) => panel.id + panel.height), ...layout.positions.keys()].join(":");
  const resetFilters = () => {
    setSearch("");
    setZoneFilter("");
    setAssetFilter("");
    setStatusFilter("");
  };
  const chooseRelated = (id: string) => {
    if (mode === "Topology" && !modelAssets.some((asset) => asset.id === id)) setMode("Service Dependencies");
    resetFilters();
    setCollapsed((current) => {
      if (!current.has(zoneFor(id).id)) return current;
      const next = new Set(current);
      next.delete(zoneFor(id).id);
      return next;
    });
    setFocus(id);
  };
  const focusInventory = (id: string) => {
    chooseRelated(id);
    workbench.current?.scrollIntoView({ block: "start" });
  };

  return (
    <div className="nx-explorer">
      <section ref={workbench} className={"nx-workbench" + (fallbackFullscreen ? " nx-workbench-expanded" : "")} aria-label="Network Explorer">
        <div className="nx-workbench-header">
          <div className="nx-mode-tabs" role="group" aria-label="Network view">
            {networkModes.map((item) => {
              const Icon = modeIcons[item];
              return <button type="button" className="nx-mode-button" key={item} onClick={() => {
                setMode(item);
                if (item === "Topology" && assetFilter === "service") setAssetFilter("");
              }}
                aria-pressed={mode === item}><Icon size={15} />{item}</button>;
            })}
          </div>
          <span className="nx-model-label">Synthetic campus model</span>
        </div>
        <div className="nx-toolbar">
          <label className="nx-search"><ScanSearch size={15} />
            <input type="search" aria-label="Search topology" placeholder="Search assets or zones" value={search}
              onChange={(event) => { setSearch(event.target.value); setCollapsed(new Set()); }} />
          </label>
          <div className="nx-filters">
            <label><span>Zone</span><select value={zoneFilter} onChange={(event) => setZoneFilter(event.target.value)}>
              <option value="">All zones</option>
              {zones.filter((zone) => modelAssets.some((asset) => zoneFor(asset.id).id === zone.id)).map((zone) => <option key={zone.id} value={zone.id}>{zone.name}</option>)}
            </select></label>
            <label><span>Asset type</span><select value={assetFilter} onChange={(event) => setAssetFilter(event.target.value)}>
              <option value="">All assets</option>
              <option value="device">Devices</option>
              {mode !== "Topology" && <option value="service">Services</option>}
              <option value="critical">Critical assets</option>
            </select></label>
            <label><span>Status</span><select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">All statuses</option>
              {Object.entries(stateLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
            </select></label>
          </div>
          {isFiltered && <button type="button" className="link nx-clear" onClick={resetFilters}>Reset filters</button>}
          <span className="nx-match-count" aria-live="polite">{matches.length} of {modelAssets.length} assets</span>
        </div>
        {mode === "Response Impact" && (
          <div className="nx-impact-bar">
            {forecast ? <>
              <label><span>Horizon result</span><select value={forecast.id} onChange={(event) => setForecastId(event.target.value)}>
                {forecasts.map((item) => <option value={item.id} key={item.id}>{item.source === "preview" ? "Captured preview" : "Recorded"} · {Object.keys(item.actions).join(", ")}</option>)}
              </select></label>
              <div className="nx-horizons" role="group" aria-label="Forecast horizon">
                {horizonSeconds.map((seconds) => <button type="button" className="nx-horizon-button" aria-pressed={horizon === seconds} key={seconds} onClick={() => setHorizon(seconds)}>{seconds} s</button>)}
              </div>
              <p>{forecast.source === "preview" ? "Captured preview" : "Recorded result"}{forecast.tick !== undefined ? " · window " + forecast.tick : ""} · {forecast.modelVersion} · Simulated seconds</p>
            </> : <p><strong>No Horizon forecast for this run.</strong> Preview a response in Horizon to inspect its service impact.</p>}
            <button type="button" className="link" onClick={() => onHorizon(planIncidentIds[0] ?? incident?.id)}>Open Horizon <ArrowUpRight size={14} /></button>
          </div>
        )}
        <div className="nx-map-info">
          <span>{mode === "Topology" ? "Modeled gateway paths. Physical links and traffic are unavailable."
            : mode === "Service Dependencies" ? "Service relationships follow the campus dependency model."
              : "Current health comes from the simulator. Forecasts are estimates for the selected Horizon response."}</span>
          {selected && <button className="link nx-mobile-inspect" type="button" onClick={() => inspector.current?.focus()}>Asset details <ChevronRight size={14} /></button>}
        </div>

        <div className="nx-inspection-layout">
          <div className={"nx-map " + (focus && layout.positions.has(focus) ? "nx-map-focused" : "")} aria-label="Network map" role="region">
            <ReactFlowProvider key={layoutKey}>
              <div className="nx-canvas">
                <ReactFlow
                  nodeTypes={nodeTypes} nodes={nodes} edges={edges}
                  fitView fitViewOptions={fitOptions} minZoom={0.23} maxZoom={2.5}
                  nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} deleteKeyCode={null}
                  zoomOnScroll={false} zoomOnDoubleClick={false}
                  onNodeClick={(_, node) => { if (node.type === "asset") setFocus(node.id); }}
                  onPaneClick={() => setFocus("")}
                  ariaLabelConfig={{ "node.a11yDescription.default": "Press Enter or Space to inspect this asset." }}
                >
                  <Background color="var(--nx-grid)" gap={17} size={0.9} />
                </ReactFlow>
                {matches.length === 0 && <p className="nx-empty-map" role="status">No assets match the current filters.</p>}
              </div>
              <div className="nx-map-footer">
                <MapControls full={isFull} toggleFullscreen={() => void toggleFullscreen()} />
                <LinkLegend mode={mode} focused={Boolean(focus && layout.positions.has(focus))} activeForecast={Boolean(forecast)} />
              </div>
            </ReactFlowProvider>
          </div>
          <section ref={inspector} tabIndex={-1} className="nx-inspector" aria-label="Selected asset">
            {selected ? <NetworkInspector
              key={selected.id + ":" + snap.run.id}
              asset={selected} device={deviceById.get(selected.id)} state={stateById.get(selected.id)!}
              graph={graph} paths={paths} snap={snap} visible={layout.positions.has(selected.id)}
              forecast={forecast} horizon={horizon}
              onSelect={chooseRelated} onClose={() => setFocus("")} onInvestigate={onInvestigate}
            /> : <div className="nx-inspector-empty"><Focus size={23} /><h2>Asset details</h2><p>Select a device or service to inspect its evidence and relationships.</p></div>}
          </section>
        </div>
      </section>
      <AssetInventory snap={snap} onSelect={focusInventory} />
    </div>
  );
}
