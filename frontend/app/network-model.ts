import { type Device, type Graph, type HorizonForecast, type Incident, type Snap, title } from "./types";

export type Asset = Graph["nodes"][number];
export type Link = Graph["edges"][number];
export type NetworkMode = "Topology" | "Service Dependencies" | "Response Impact";
export type AssetState = { tone: "normal" | "attention" | "risk"; label: string };

export const networkModes = ["Topology", "Service Dependencies", "Response Impact"] as const;
export const stateLabels = { normal: "Normal", attention: "Attention", risk: "At risk" } as const;

// Presentation groups for the simulated campus. Connectivity comes from Graph.edges.
export const zones = [
  { id: "core", name: "Network core", members: ["gateway", "standby", "backbone"] },
  { id: "medical", name: "Medical monitoring", members: ["sensor", "medical_monitor", "care_console"] },
  { id: "security", name: "Physical security", members: ["camera", "lock", "reader", "video_monitor", "entry_control", "security_console"] },
  { id: "facilities", name: "Building systems", members: ["temp", "air", "light", "climate", "lighting"] },
  { id: "other", name: "Other campus assets", members: [] },
] as const;

export const zoneFor = (id: string) => zones.find((zone) => zone.members.some((member) => member === id)) ?? zones[4];

const labels: Record<string, string> = {
  backbone: "Campus backbone", medical_monitor: "Medical monitoring", video_monitor: "Video monitoring",
  entry_control: "Entry control", climate: "Climate control", sensor: "Medical sensor",
  care_console: "Care console", reader: "Lobby reader", lock: "Smart lock", temp: "Thermometer",
  air: "Air sensor", gateway: "East gateway", standby: "West gateway", light: "Lighting controller",
  lighting: "Lighting service", security_console: "Security console", camera: "CCTV camera",
};
export function assetName(id: string, device?: Device) {
  return labels[id] ?? device?.name ?? title(id);
}

export function networkPaths(graph: Graph) {
  const devices = new Set(graph.nodes.filter((node) => node.type === "device").map((node) => node.id));
  return graph.edges.filter((edge) => edge.target === "backbone" && devices.has(edge.source));
}

export function openIncident(incident: Incident) {
  return incident.case ? incident.case.status !== "resolved" : Boolean(incident.lease_active || incident.state === "human_review");
}

export function assetState(asset: Asset, device: Device | undefined, health: number | undefined, openCases: Incident[]): AssetState {
  if (asset.type === "service") {
    if (health === undefined) return { tone: "attention", label: "Readback unavailable" };
    if (health === 0) return { tone: "risk", label: "Unavailable" };
    if (health < (asset.threshold ?? 0)) return { tone: "risk", label: "Below service floor" };
    if (health < 1) return { tone: "attention", label: "Reduced health" };
  } else {
    if (!device) return { tone: "attention", label: "State unavailable" };
    if (device.condition === 0) return { tone: "risk", label: "Unavailable" };
    if (device.policies.includes("isolate")) return { tone: "risk", label: "Isolated" };
    if (device.policies.some((action) => action !== "monitor")) return { tone: "attention", label: "Control active" };
    if (device.condition < 1) return { tone: "attention", label: "Reduced capacity" };
    if (openCases.some((row) => row.state === "human_review" || row.case?.status === "escalated")) {
      return { tone: "attention", label: "Review pending" };
    }
  }
  return { tone: "normal", label: "Normal" };
}

export const linkId = ({ source, target }: Link) => source + "-" + target;

// Keep the real traversed links so drawing a path cannot imply adjacency.
export function tracePaths(links: Link[], start: string[], direction: "upstream" | "downstream") {
  const nodes = new Set(start);
  const paths = new Set<string>();
  const queue = [...start];
  const from = direction === "upstream" ? "target" : "source";
  const to = from === "target" ? "source" : "target";
  for (const current of queue) {
    for (const link of links) {
      if (link[from] !== current) continue;
      paths.add(linkId(link));
      if (nodes.has(link[to])) continue;
      nodes.add(link[to]);
      queue.push(link[to]);
    }
  }
  return { nodes, paths };
}

export type ImpactForecast = {
  id: string;
  source: "preview" | "recorded";
  runId: number;
  tick?: number;
  modelVersion: string;
  actions: Record<string, string>;
  predicted: HorizonForecast;
  verification?: Incident["temporal_verification"];
};

export function recordedForecasts(snap: Snap): ImpactForecast[] {
  const forecasts = new Map<string, ImpactForecast>();
  for (const incident of snap.incidents) {
    const plan = incident.foresight_plan;
    if (!plan?.predicted) continue;
    const id = incident.joint_group ?? incident.id;
    const previous = forecasts.get(id);
    if (previous) {
      previous.actions[incident.id] = plan.selected_action;
    } else {
      forecasts.set(id, {
        id, source: "recorded", runId: snap.run.id, modelVersion: plan.model_version,
        actions: { [incident.id]: plan.selected_action }, predicted: plan.predicted,
        verification: incident.temporal_verification,
      });
    }
  }
  return [...forecasts.values()];
}
