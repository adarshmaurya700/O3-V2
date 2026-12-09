type Observation = {
  device: string;
  time: string;
  tick: number;
  protocol: string;
  bytes_sent: number;
  bytes_received: number;
  packets_s: number;
  latency_ms: number;
  destinations: number;
  failures: number;
  heartbeat_errors: number;
  connections?: number;
  availability?: number;
};
export type Sample = Observation & {
  id: number;
  received_at?: string | null;
  flagged?: boolean;
  replayed_from?: number | null;
};
export type SocAlert = {
  seq: number;
  id: string;
  run: number;
  sample_id: number;
  device: string;
  category: string;
  title: string;
  severity: string;
  reason: string;
  detection: Incident["detection"];
  event_time: string;
  received_at: string | null;
  status: "new" | "under_review" | "linked_to_incident" | "dismissed" | "closed";
  disposition: string | null;
  incident_id: string | null;
  created_at: string;
  updated_at: string;
};
export type AnalystActor = { username: string; role: "analyst" | "lead" };
export type Session = { mode: "analyst" | "simulation"; actor: AnalystActor | null };
export type Classification = "unclassified" | "threat" | "benign" | "false_positive";
export type CaseRecord = {
  status: "new" | "investigating" | "escalated" | "resolved";
  assignee: string | null;
  classification: Classification;
  version: number;
};
export const classificationLabels: Record<Classification, string> = {
  unclassified: "Unclassified",
  threat: "Confirmed threat",
  benign: "Benign activity",
  false_positive: "False positive",
};
export type Device = {
  id: string;
  name: string;
  category: string;
  critical: boolean;
  condition: number;
  policies: string[];
};
export type Probe = {
  residual: number;
  availability: number;
  safe: boolean;
  contained: boolean;
  delivered_beacons: number;
  violations: string[];
  affected: string[];
};
export type Candidate = {
  action: string;
  residual: number;
  availability: number;
  affected: string[];
  reasons: string[];
};
export const horizonSeconds = ["15", "30", "60"] as const;
export type HorizonSeconds = (typeof horizonSeconds)[number];
export type ServiceEstimate = {
  predicted: number;
  lower_90: number;
  upper_90: number;
  service_floor: number;
};
export type HorizonForecast = Record<HorizonSeconds, {
  services: Record<string, ServiceEstimate>;
  residual_risk: { predicted: number; lower_90: number; upper_90: number; budget: number };
}>;
export type Incident = {
  sample: number;
  last_sample: number;
  id: string;
  device: string;
  state: string;
  kind: string;
  count: number;
  policy: string;
  selected?: string;
  lease_active?: boolean;
  joint_group?: string;
  playbook: string;
  telemetry: Observation;
  latest: Observation;
  received_at?: string | null;
  case?: CaseRecord;
  priority: {
    level: string;
    score: number;
    downstream: string[];
    factors: Record<string, number>;
  };
  detection: {
    score: number;
    threshold: number;
    votes: number;
    scores?: Record<string, number>;
    evidence: { feature: string; value: number; baseline: number }[];
  };
  verification?: Probe;
  rollback_verification?: Probe;
  recovery_verification?: Probe;
  temporal_verification?: {
    verified: boolean;
    prediction_disagreement: boolean;
    prediction_observation_service_error_max: number;
    prediction_observation_risk_error: number;
    observed_mean_services_60s: Record<string, number>;
    predicted_mean_services_60s: Record<string, number>;
    observed_floor_breaches: string[];
  };
  foresight_plan?: {
    model_version: string;
    forecast_method: string;
    selected_action: string;
    predicted?: HorizonForecast;
  };
  candidates: Candidate[];
};
export type CommandResult = {
  sample?: number;
  incident?: Incident | null;
  state?: string;
};
export type EventRow = {
  seq: number;
  incident: string | null;
  event: string;
  tick: number;
  occurred_at?: string | null;
  details: Record<string, unknown>;
};
export type Snap = {
  run: { id: number; seed: number; tick: number; running: number };
  telemetry: Sample[];
  devices: Device[];
  services: Record<string, number>;
  incidents: Incident[];
  audit: EventRow[];
};
export type Graph = {
  nodes: {
    id: string;
    type: string;
    critical: boolean;
    threshold?: number;
    category?: string;
  }[];
  edges: { source: string; target: string; redundant: boolean }[];
};
export type Book = {
  id: string;
  name: string;
  trigger: string;
  preconditions: string[];
  steps: string[];
  expected: string;
  failure: string;
  rollback: string;
  recovery: string;
};
export type Model = {
  precision: number;
  recall: number;
  f1: number;
  fpr: number;
  pr_auc_ap: number;
  matrix: number[][];
  unseen_recall: number;
  unseen_backup_fpr: number;
  mean_detected_latency_s: number;
};
export type Strategy = {
  cases: number;
  containment_rate: number;
  mean_availability: number;
  critical_violations: number;
  human_reviews: number;
  unnecessary_isolations: number;
  rollback_success: number;
  mean_triage_s: number;
  mean_response_s: number;
};
export type Results = {
  ml: { models: Record<string, Model>; test_windows: number };
  response: Record<string, Strategy>;
  temporal_detector?: {
    version: string;
    temporal_model: { algorithm: string; threshold: number; threshold_tuned_on: string };
    held_out_family_metrics: Record<string, Record<string, unknown>>;
    known_profile_seed_summary: Record<string, { mean_f1_across_seeds: number; sd_f1_across_seeds: number }>;
    unseen_profile_seed_summary: Record<string, { mean_f1_across_seeds: number; sd_f1_across_seeds: number }>;
    split: { primary_test: { windows: number; unseen_families: string[] }; independent_seed_tests: number[] };
    production_detector_changed: boolean;
  };
  foresight?: {
    model_version: string;
    selected_method: string;
    feature_count: number;
    horizons_seconds: number[];
    validation: Record<string, unknown>;
    test: {
      trajectories: number;
      feature_rows: number;
      learned_90_interval_service_coverage: number;
      metrics_by_method: Record<string, {
        service_mae: number;
        service_rmse: number;
        residual_risk_mae: number;
        breach_precision: number;
        breach_recall: number;
        time_to_degradation_mae_seconds: number | null;
      }>;
    };
    test_data_used_for_selection: boolean;
  };
};
export async function read<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch("/api/" + path, { cache: "no-store", signal });
  if (!res.ok)
    throw new Error("Could not load " + path + " (" + res.status + ")");
  return res.json();
}
export const title = (s: string) => s.replaceAll("_", " ");
export const pct = (v: number) => (v * 100).toFixed(1) + "%";
const fullUtc = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  dateStyle: "medium",
  timeStyle: "medium",
});
export function utcTimestamp(value: string | null | undefined): string {
  if (!value) return "Unavailable";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Unavailable" : fullUtc.format(parsed) + " UTC";
}
