"use client";

import { useEffect, useState } from "react";
import { Results, pct, title } from "./types";
import "./analytics.css";

const modelNames: Record<string, string> = {
  rules: "Rules only",
  global_if: "Global Isolation Forest",
  device_if: "Device Isolation Forest",
  random_forest: "Random Forest",
  hybrid: "O₃ hybrid",
};
const modelName = (key: string) => modelNames[key] ?? title(key);
const shortNames: Record<string, string> = {
  global_if: "Global IF",
  device_if: "Device IF",
  manual_simulated: "Simulated manual",
  criticality_aware: "Criticality-aware",
  dependency_aware: "Dependency-aware",
  fixed_rule: "Fixed rules",
};
const tabs = ["All results", "ML performance", "Response analytics", "Foresight + Arena"] as const;
type Tab = (typeof tabs)[number];
type ArenaSummary = {
  id: string;
  status: string;
  suite?: string;
  seed?: number;
  completed_scenarios?: number;
  manifest_sha256?: string;
  response_comparison?: Record<string, {
    threat_containment_rate: number;
    case_detection_recall: number;
    false_positive_cases: number;
    mean_weighted_availability_60s: number;
    service_floor_violation_replicates: number;
    human_review_cases: number;
    rollback_success_rate: number | null;
    mean_response_latency_ms: number;
    prediction_disagreement_cases: number;
  }> | null;
  temporal_detector?: {
    held_out_family_metrics: Record<string, { all_test_families: { f1: number; precision: number; recall: number; false_positive_rate: number } }>;
    known_profile_seed_summary: Record<string, { mean_f1_across_seeds: number; sd_f1_across_seeds: number }>;
    unseen_profile_seed_summary: Record<string, { mean_f1_across_seeds: number; sd_f1_across_seeds: number }>;
    split: { primary_test: { windows: number }; independent_seed_tests: number[] };
    production_detector_changed: boolean;
  } | null;
};

function Metric({
  label,
  value,
  detail,
  icon,
}: {
  label: string;
  value: string;
  detail: string;
  icon: "target" | "time" | "shield" | "layers";
}) {
  const paths = {
    target: (
      <>
        <circle cx="12" cy="12" r="7" />
        <circle cx="12" cy="12" r="2.5" />
        <path d="M12 2v4m0 12v4M2 12h4m12 0h4" />
      </>
    ),
    time: (
      <>
        <circle cx="12" cy="12" r="8" />
        <path d="M12 6v6l4 2" />
      </>
    ),
    shield: (
      <>
        <path d="M12 2.5 20 6v6c0 4.1-3.7 7.7-8 9.5C7.7 19.7 4 16.1 4 12V6z" />
        <path d="m8.5 12 2.3 2.2 4.8-5" />
      </>
    ),
    layers: (
      <>
        <path d="m2.5 8 9.5-5 9.5 5-9.5 5zM3 12l9 5 9-5M3 16l9 5 9-5" />
      </>
    ),
  };
  return (
    <div className="bench-stat">
      <span aria-hidden="true" className={"bench-symbol bench-symbol-" + icon}>
        <svg
          width="22"
          height="22"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          {paths[icon]}
        </svg>
      </span>
      <div>
        <div className="bench-stat-label">{label}</div>
        <strong>{value}</strong>
        <small>{detail}</small>
      </div>
    </div>
  );
}

type SeriesRow = { label: string; values: number[]; highlight?: boolean };
function ComparisonChart({
  rows,
  legend,
  maximum,
  format,
}: {
  rows: SeriesRow[];
  legend: string[];
  maximum: number;
  format: (value: number) => string;
}) {
  return (
    <div className="bench-comparison">
      <div className="bench-legend">
        {legend.map((label, i) => (
          <span key={label}>
            <i className={"bench-swatch tone-" + i} />
            {label}
          </span>
        ))}
      </div>
      <div className="bench-chart-rows">
        {rows.map((row) => (
          <div
            key={row.label}
            className={
              "bench-chart-row" + (row.highlight ? " bench-accent" : "")
            }
          >
            <span className="bench-chart-name">{row.label}</span>
            <div className="bench-rails">
              {row.values.map((v, i) => (
                <div
                  key={i}
                  role="img"
                  aria-label={row.label + ", " + legend[i] + ", " + format(v)}
                  className="bench-measure"
                >
                  <div className="bench-track" aria-hidden="true">
                    <i
                      className={"tone-" + i}
                      style={{
                        width: Math.min(100, (100 * v) / maximum) + "%",
                      }}
                    />
                  </div>
                  <span aria-hidden="true">{format(v)}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Analytics({ data }: { data: Results }) {
  const [tab, setTab] = useState<Tab>("All results");
  const [matrixKey, setMatrixKey] = useState("hybrid");
  const [arena, setArena] = useState<ArenaSummary | null>(null);
  const [arenaUnavailable, setArenaUnavailable] = useState(false);
  useEffect(() => {
    let active = true;
    fetch("/api/arena/summary/latest", { cache: "no-store" })
      .then(async (response) => {
        if (response.status === 404) {
          if (active) setArenaUnavailable(true);
          return null;
        }
        if (!response.ok) throw Error("Could not load the latest Arena result");
        return (await response.json()) as ArenaSummary;
      })
      .then((result) => {
        if (active && result) setArena(result);
      })
      .catch(() => {
        if (active) setArenaUnavailable(true);
      });
    return () => {
      active = false;
    };
  }, []);
  const models = Object.entries(data.ml.models);
  const strategies = Object.entries(data.response);
  const model = data.ml.models[matrixKey] ?? models[0]?.[1];
  const hybrid = data.ml.models.hybrid;
  const o3 = data.response.dependency_aware;
  const detection = tab !== "Response analytics" && tab !== "Foresight + Arena";
  const response = tab !== "ML performance" && tab !== "Foresight + Arena";
  const temporalDetector = data.temporal_detector;
  const seconds = (value: number) => value.toFixed(1) + " s";
  const maxResponse = Math.max(
    1,
    ...strategies.map(([, s]) => s.mean_response_s),
  );
  const matrix = model?.matrix;
  const counts = matrix
    ? [matrix[0][0], matrix[1][1], matrix[0][1], matrix[1][0]]
    : [];
  const total = counts.reduce((sum, n) => sum + n, 0);
  const matrixLabels = [
    "True negatives",
    "True positives",
    "False positives",
    "False negatives",
  ];
  const donutColors = ["#2465b1", "#4997dc", "#e9a336", "#b85d70"];
  let start = 0;
  const segments = counts.map((n, i) => {
    const end = start + (n / (total || 1)) * 100;
    const stop = donutColors[i] + " " + start + "% " + end + "%";
    start = end;
    return stop;
  });
  return (
    <div className="o3-benchmark">
      <div className="bench-toolbar">
        <div
          className="bench-switch"
          role="group"
          aria-label="Analytics sections"
        >
          {tabs.map((t) => (
            <button key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>
              {t}
            </button>
          ))}
        </div>
        <span className="bench-scope">Synthetic benchmark</span>
      </div>
      <div className="bench-stats">
        {hybrid && (
          <Metric
            icon="target"
            label="Detection accuracy"
            value={pct(
              (hybrid.matrix[0][0] + hybrid.matrix[1][1]) /
                data.ml.test_windows,
            )}
            detail="Hybrid detector"
          />
        )}
        {o3 && (
          <Metric
            icon="time"
            label="Mean response"
            value={seconds(o3.mean_response_s)}
            detail="Simulated O₃ workflow"
          />
        )}
        {hybrid && (
          <Metric
            icon="shield"
            label="False-positive rate"
            value={pct(hybrid.fpr)}
            detail="Hybrid detector"
          />
        )}
        {o3 && (
          <Metric
            icon="layers"
            label="Within risk budget"
            value={pct(o3.containment_rate)}
            detail={o3.cases + " simulated incidents"}
          />
        )}
      </div>

      <div className="bench-columns">
        {detection && (
          <section className="panel bench-panel">
            <h2>Model performance</h2>
            <p>
              Precision and recall on {data.ml.test_windows.toLocaleString()}{" "}
              held-out telemetry windows.
            </p>
            <ComparisonChart
              legend={["Precision", "Recall"]}
              maximum={1}
              format={pct}
              rows={models.map(([k, m]) => ({
                label: shortNames[k] ?? modelName(k),
                values: [m.precision, m.recall],
                highlight: k === "hybrid",
              }))}
            />
          </section>
        )}
        {response && (
          <section className="panel bench-panel">
            <h2>Mean response time</h2>
            <p>
              Simulated seconds from onset to an applied control. Manual timing
              includes an assumed review delay.
            </p>
            <ComparisonChart
              legend={["Response time"]}
              maximum={Math.ceil(maxResponse / 10) * 10}
              format={seconds}
              rows={strategies.map(([k, s]) => ({
                label: shortNames[k] ?? title(k),
                values: [s.mean_response_s],
                highlight: k === "dependency_aware",
              }))}
            />
          </section>
        )}
        {detection && matrix && (
          <section className="panel bench-panel">
            <div className="bench-heading">
              <h2>Classification outcomes</h2>
              <select
                aria-label="Detector for classification outcomes"
                value={data.ml.models[matrixKey] ? matrixKey : models[0][0]}
                onChange={(e) => setMatrixKey(e.target.value)}
              >
                {models.map(([key]) => (
                  <option key={key} value={key}>
                    {modelName(key)}
                  </option>
                ))}
              </select>
            </div>
            <div className="bench-breakdown">
              <div
                className="bench-donut"
                aria-hidden="true"
                style={{
                  background: total
                    ? "conic-gradient(" + segments.join(",") + ")"
                    : "#dce5ee",
                }}
              >
                <div>
                  <strong>{total.toLocaleString()}</strong>
                  <small>Test windows</small>
                </div>
              </div>
              <ul className="bench-values">
                {counts.map((n, i) => (
                  <li key={matrixLabels[i]}>
                    <span>
                      <i
                        className="bench-swatch"
                        style={{ backgroundColor: donutColors[i] }}
                      />
                      {matrixLabels[i]}
                    </span>
                    <strong>{n.toLocaleString()}</strong>
                  </li>
                ))}
              </ul>
            </div>
          </section>
        )}
        {detection && (
          <section className="panel bench-panel">
            <h2>Model benchmark</h2>
            <div
              className="bench-scroll"
              tabIndex={0}
              role="region"
              aria-label="Model benchmark metrics"
            >
              <table>
                <thead>
                  <tr>
                    {[
                      "Detector",
                      "F1",
                      "Precision",
                      "Recall",
                      "FPR",
                      "Avg. precision",
                    ].map((h) => (
                      <th scope="col" key={h}>
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {models.map(([k, m]) => (
                    <tr
                      key={k}
                      className={k === "hybrid" ? "bench-highlight" : ""}
                    >
                      <th scope="row">{modelName(k)}</th>
                      {[m.f1, m.precision, m.recall, m.fpr, m.pr_auc_ap].map(
                        (v, i) => (
                          <td key={i}>{pct(v)}</td>
                        ),
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>

      {detection && (
        <section className="panel bench-panel">
          <h2>Unseen scenarios and detection latency</h2>
          <p>
            Slow fan-out and benign backup appear only in the test split.
            Latency is measured to the first flagged window in detected
            episodes.
          </p>
          <div
            className="bench-scroll"
            tabIndex={0}
            role="region"
            aria-label="Held-out scenario results"
          >
            <table>
              <thead>
                <tr>
                  {[
                    "Detector",
                    "Slow fan-out recall",
                    "Backup false-positive rate",
                    "Mean detection latency",
                    "TN / FP / FN / TP",
                  ].map((h) => (
                    <th scope="col" key={h}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {models.map(([k, m]) => (
                  <tr
                    key={k}
                    className={k === "hybrid" ? "bench-highlight" : ""}
                  >
                    <th scope="row">{modelName(k)}</th>
                    <td>{pct(m.unseen_recall)}</td>
                    <td>{pct(m.unseen_backup_fpr)}</td>
                    <td>
                      {m.mean_detected_latency_s == null
                        ? "—"
                        : seconds(m.mean_detected_latency_s)}
                    </td>
                    <td>{m.matrix.flat().join(" / ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {response && (
        <section className="panel bench-panel">
          <h2>Response comparison</h2>
          <p>
            Each workflow received the same events and starting conditions. Risk
            budget and availability come from the resulting service and traffic
            probes.
          </p>
          <div
            className="bench-scroll"
            tabIndex={0}
            role="region"
            aria-label="Response strategy results"
          >
            <table>
              <thead>
                <tr>
                  {[
                    "Workflow",
                    "Cases",
                    "Within risk budget",
                    "Availability",
                    "Floor violations",
                    "Avoidable isolations",
                    "Rollback",
                    "Triage",
                    "Response",
                  ].map((h) => (
                    <th scope="col" key={h}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {strategies.map(([k, s]) => (
                  <tr
                    key={k}
                    className={
                      k === "dependency_aware" ? "bench-highlight" : ""
                    }
                  >
                    <td className="bench-treatment">{title(k)}</td>
                    <td>{s.cases}</td>
                    <td>{pct(s.containment_rate)}</td>
                    <td>{pct(s.mean_availability)}</td>
                    <td>{s.critical_violations}</td>
                    <td>{s.unnecessary_isolations}</td>
                    <td>{pct(s.rollback_success)}</td>
                    <td>{seconds(s.mean_triage_s)}</td>
                    <td>{seconds(s.mean_response_s)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {tab === "Foresight + Arena" && (
        <div className="bench-new-results">
          <section className="panel bench-panel">
            <h2>Foresight temporal prediction</h2>
            {data.foresight ? (
              <>
                <p>
                  {data.foresight.model_version} · selected by validation service RMSE · {data.foresight.horizons_seconds.join(" / ")} second horizons · {data.foresight.test.trajectories} held-out trajectories.
                </p>
                <div className="bench-scroll" tabIndex={0} role="region" aria-label="Foresight test metrics">
                  <table>
                    <thead>
                      <tr><th>Method</th><th>Service MAE</th><th>Service RMSE</th><th>Risk MAE</th><th>Breach precision</th><th>Breach recall</th><th>Time to degradation</th></tr>
                    </thead>
                    <tbody>
                      {Object.entries(data.foresight.test.metrics_by_method as Record<string, {
                        service_mae: number; service_rmse: number; residual_risk_mae: number;
                        breach_precision: number; breach_recall: number; time_to_degradation_mae_seconds: number | null;
                      }>).map(([method, metric]) => (
                        <tr key={method} className={method === data.foresight?.selected_method ? "bench-highlight" : ""}>
                          <th scope="row">{title(method)}</th>
                          <td>{metric.service_mae.toFixed(4)}</td>
                          <td>{metric.service_rmse.toFixed(4)}</td>
                          <td>{metric.residual_risk_mae.toFixed(4)}</td>
                          <td>{pct(metric.breach_precision)}</td>
                          <td>{pct(metric.breach_recall)}</td>
                          <td>{metric.time_to_degradation_mae_seconds == null ? "—" : seconds(metric.time_to_degradation_mae_seconds)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="bench-caveat">
                  Validation-calibrated 90% intervals covered {pct(Number(data.foresight.test.learned_90_interval_service_coverage))} of held-out service values. Test rows were not used to select the model.
                </p>
              </>
            ) : <p>Foresight evaluation is not present in the generated benchmark yet.</p>}
          </section>
          {temporalDetector && (
            <section className="panel bench-panel">
              <h2>Temporal detector research comparison</h2>
              <p>Validation-frozen thresholds on held-out families, independent seeds, and synthetic unseen profiles. The production hybrid remains active.</p>
              <div className="bench-scroll" tabIndex={0} role="region" aria-label="Temporal detector results">
                <table>
                  <thead><tr><th>Detector</th><th>Test F1</th><th>Precision</th><th>Recall</th><th>FPR</th><th>Known profile mean F1</th><th>Unseen profile mean F1</th></tr></thead>
                  <tbody>
                    {Object.entries(temporalDetector.held_out_family_metrics).map(([name, result]) => {
                      const metrics = result.all_test_families as { f1: number; precision: number; recall: number; false_positive_rate: number };
                      return <tr key={name} className={name === "temporal_random_forest" ? "bench-highlight" : ""}>
                        <th scope="row">{title(name)}</th><td>{pct(metrics.f1)}</td><td>{pct(metrics.precision)}</td><td>{pct(metrics.recall)}</td><td>{pct(metrics.false_positive_rate)}</td>
                        <td>{pct(temporalDetector.known_profile_seed_summary[name]?.mean_f1_across_seeds ?? 0)}</td>
                        <td>{pct(temporalDetector.unseen_profile_seed_summary[name]?.mean_f1_across_seeds ?? 0)}</td>
                      </tr>;
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          )}
          <section className="panel bench-panel">
            <h2>Latest Arena response comparison</h2>
            {arena?.response_comparison ? (
              <>
                <p>{title(arena.suite ?? "Arena run")} · {arena.completed_scenarios} synthetic cases · seed {arena.seed} · manifest {arena.manifest_sha256?.slice(0, 18)}…</p>
                <div className="bench-scroll" tabIndex={0} role="region" aria-label="Latest Arena response comparison">
                  <table>
                    <thead><tr><th>Strategy</th><th>Threat containment</th><th>Detection recall</th><th>False-positive cases</th><th>Service availability</th><th>Floor breach replicates</th><th>Reviews</th><th>Rollback success</th><th>Latency ms</th></tr></thead>
                    <tbody>{Object.entries(arena.response_comparison).map(([name, metric]) => <tr key={name} className={name === "o3_foresight_joint" ? "bench-highlight" : ""}>
                      <th scope="row">{title(name)}</th><td>{pct(metric.threat_containment_rate)}</td><td>{pct(metric.case_detection_recall)}</td><td>{metric.false_positive_cases}</td><td>{pct(metric.mean_weighted_availability_60s)}</td><td>{metric.service_floor_violation_replicates}</td><td>{metric.human_review_cases}</td><td>{metric.rollback_success_rate == null ? "—" : pct(metric.rollback_success_rate)}</td><td>{metric.mean_response_latency_ms.toFixed(2)}</td>
                    </tr>)}</tbody>
                  </table>
                </div>
              </>
            ) : (
              <p>{arenaUnavailable ? "No completed Arena report yet. Run the quick or comprehensive suite in Simulation Lab." : "Arena run status: " + (arena?.status ?? "loading")}</p>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
