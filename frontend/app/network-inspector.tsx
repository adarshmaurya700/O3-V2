import { useEffect, useState } from "react";
import { ArrowDownRight, ArrowUpRight, ChevronLeft, ChevronRight, X } from "lucide-react";
import { Badge, signalName } from "./incident-views";
import { LinkedAlerts } from "./linked-alerts";
import { Timestamp } from "./operations-views";
import { NetworkIcon } from "./network-icons";
import { type Asset, type AssetState, type ImpactForecast, type Link, assetName, tracePaths, zoneFor } from "./network-model";
import { type Device, type Graph, type HorizonSeconds, type Incident, type Sample, type Snap, pct, read, title } from "./types";

const tabs = ["Overview", "Relationships", "Alerts", "Telemetry", "Incidents"] as const;
const pageSize = 8;

function Telemetry({ device, revision }: { device: string; revision: number | undefined }) {
  const [cursors, setCursors] = useState([0]);
  const [records, setRecords] = useState<Sample[] | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const after = cursors.at(-1) ?? 0;
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    const params = new URLSearchParams({ device, after: String(after), limit: String(pageSize + 1) });
    read<Sample[]>("telemetry?" + params, controller.signal).then(setRecords).catch((failure) => {
      if (!controller.signal.aborted) setError(String(failure));
    });
    return () => controller.abort();
  }, [after, device, refresh, revision]);

  const page = records?.slice(0, pageSize) ?? [];
  return (
    <>
      <h3>Recorded telemetry</h3>
      <p>Five-second synthetic observation windows from this device.</p>
      {error ? <div role="status" className="nx-inspector-note">
        <p>{error}</p><button type="button" className="link" onClick={() => setRefresh((current) => current + 1)}>Retry</button>
      </div> : !records ? <p role="status">Loading telemetry…</p>
        : !page.length ? <p>No stored observations at this position in the run.</p>
        : <div className="nx-records">{page.map((sample) => (
          <details key={sample.id} className="nx-record">
            <summary><strong>Window {sample.tick}</strong><span>{sample.protocol} · {sample.packets_s.toFixed(1)} pkt/s</span></summary>
            <dl className="nx-facts">
              <div><dt>Sample ID</dt><dd>{sample.id}</dd></div>
              <div><dt>Simulated event time</dt><dd><Timestamp value={sample.time} /></dd></div>
              <div><dt>Actual receipt time</dt><dd><Timestamp value={sample.received_at} /></dd></div>
              <div><dt>Detector flag</dt><dd>{sample.flagged === undefined ? "Unavailable" : sample.flagged ? "Flagged" : "Clear"}</dd></div>
              <div><dt>Latency</dt><dd>{sample.latency_ms} ms</dd></div>
              <div><dt>Destinations</dt><dd>{sample.destinations}</dd></div>
              {sample.replayed_from != null && <div><dt>Replay source</dt><dd>Sample {sample.replayed_from}</dd></div>}
            </dl>
          </details>
        ))}</div>}
      <div className="nx-pages">
        <small>Page {cursors.length}</small>
        <button type="button" className="soc-icon" aria-label="Previous telemetry page" disabled={cursors.length < 2 || !records}
          onClick={() => { setRecords(null); setCursors((current) => current.slice(0, -1)); }}><ChevronLeft size={16} /></button>
        <button type="button" className="soc-icon" aria-label="Next telemetry page" disabled={!records || records.length <= pageSize}
          onClick={() => { setRecords(null); setCursors((current) => [...current, page[pageSize - 1].id]); }}><ChevronRight size={16} /></button>
      </div>
    </>
  );
}

function RelatedAssets({ heading, entries, direct, onSelect }: {
  heading: string;
  entries: string[];
  direct: Link[];
  onSelect: (id: string) => void;
}) {
  return (
    <div className="nx-related-group">
      <h3>{heading}</h3>
      {entries.length ? <ul className="nx-related">
        {entries.map((id) => (
          <li key={id}>
            <button type="button" onClick={() => onSelect(id)}>
              <NetworkIcon name={id} size={15} />
              <span>{assetName(id)}</span>
              {direct.find((link) => link.source === id || link.target === id)?.redundant && <small>Redundant</small>}
              <ChevronRight size={13} />
            </button>
          </li>
        ))}
      </ul> : <p>No modeled relationships in this direction.</p>}
    </div>
  );
}

function IncidentRecords({ incidents, onInvestigate }: {
  incidents: Incident[];
  onInvestigate: (id: string) => void;
}) {
  return (
    <>
      <h3>Related incidents</h3>
      {incidents.length === 0 ? <p>No related incidents in this run.</p> : (
        <ul className="nx-incident-records">{incidents.map((item) => (
          <li key={item.id}>
            <button type="button" className="link" onClick={() => onInvestigate(item.id)}>{signalName(item)} <ArrowUpRight size={13} /></button>
            <span>{item.id} · {assetName(item.device)}</span>
            <div><Badge value={item.priority.level} />
              <small>{item.case ? "Case " + title(item.case.status) + " · " : ""}Response {title(item.state)}</small>
            </div>
          </li>
        ))}</ul>
      )}
    </>
  );
}

function ForecastEvidence({ forecast, horizon, asset, current, relatedServices, incidents, onSelect }: {
  forecast: ImpactForecast;
  horizon: HorizonSeconds;
  asset: Asset;
  current: number | undefined;
  relatedServices: string[];
  incidents: Incident[];
  onSelect: (id: string) => void;
}) {
  const estimate = forecast.predicted[horizon]?.services[asset.id];
  const readback = forecast.verification?.observed_mean_services_60s?.[asset.id];
  const proposed = incidents.find((item) => item.device === asset.id && Object.hasOwn(forecast.actions, item.id));
  const services = relatedServices.filter((id) => forecast.predicted[horizon]?.services[id] !== undefined);
  if (!estimate && !proposed) return null;
  return (
    <section className="nx-forecast-evidence" aria-label="Horizon forecast evidence">
      <h3><ArrowDownRight size={15} /> Horizon · {horizon} simulated seconds</h3>
      {estimate && <>
        <dl className="nx-facts">
          <div><dt>Current simulator health</dt><dd>{current === undefined ? "Unavailable" : pct(current)}</dd></div>
          <div className="nx-predicted"><dt>Predicted service health</dt><dd>{pct(estimate.predicted)}</dd></div>
          <div><dt>Nominal 90% interval</dt><dd>{pct(estimate.lower_90)}–{pct(estimate.upper_90)}</dd></div>
          <div><dt>Minimum service health</dt><dd>{pct(estimate.service_floor)}</dd></div>
          {horizon === "60" && readback !== undefined && <div><dt>Independent 60 s readback</dt><dd>{pct(readback)}</dd></div>}
        </dl>
        {estimate.predicted < estimate.service_floor && <p className="nx-floor-note">The estimate is below the configured service floor.</p>}
      </>}
      {proposed && <p>{forecast.source === "preview" ? "Proposed" : "Recorded"} control · <strong>{title(forecast.actions[proposed.id])}</strong></p>}
      {proposed && services.length > 0 && <ul className="nx-forecast-links">{services.map((id) =>
        <li key={id}><button className="link" onClick={() => onSelect(id)}>{assetName(id)} <ChevronRight size={13} /></button></li>,
      )}</ul>}
      {forecast.verification && <p>Independent verification {forecast.verification.verified ? "passed" : "failed"}
        {forecast.verification.prediction_disagreement ? " · forecast disagreed with readback" : ""}.</p>}
    </section>
  );
}

export function NetworkInspector({ asset, device, state, graph, paths, snap, visible, forecast, horizon, onSelect, onClose, onInvestigate }: {
  asset: Asset;
  device?: Device;
  state: AssetState;
  graph: Graph;
  paths: Link[];
  snap: Snap;
  visible: boolean;
  forecast?: ImpactForecast;
  horizon: HorizonSeconds;
  onSelect: (id: string) => void;
  onClose: () => void;
  onInvestigate: (id: string) => void;
}) {
  const [tab, setTab] = useState<(typeof tabs)[number]>("Overview");
  const latest = snap.telemetry.find((record) => record.device === asset.id);
  const health = snap.services[asset.id];
  const linked = snap.incidents.filter((row) => row.device === asset.id || row.priority.downstream.includes(asset.id));
  const upstream = [...tracePaths(graph.edges, [asset.id], "upstream").nodes].slice(1);
  const downstream = [...tracePaths(graph.edges, [asset.id], "downstream").nodes].slice(1);
  const inputs = graph.edges.filter((edge) => edge.target === asset.id);
  const outputs = graph.edges.filter((edge) => edge.source === asset.id);
  const connected = paths.filter((edge) => edge.source === asset.id || edge.target === asset.id);

  return (
    <>
      <header className="nx-inspector-header">
        <span className="nx-inspector-icon"><NetworkIcon name={asset.id} size={19} /></span>
        <div><h2>{assetName(asset.id, device)}</h2><p>{zoneFor(asset.id).name} · {asset.category ?? "Service"}</p></div>
        <button type="button" className="soc-icon" aria-label="Close asset details" onClick={onClose}><X size={15} /></button>
      </header>
      <div className="nx-inspector-tabs" role="group" aria-label="Asset evidence">
        {tabs.map((item) => <button type="button" className="nx-evidence-button" key={item} aria-pressed={tab === item} onClick={() => setTab(item)}>{item}</button>)}
      </div>
      <div className="nx-inspector-content">
        {!visible && <div className="nx-inspector-note">
          <p>This asset is outside the current map view.</p>
          <button type="button" className="link" onClick={() => onSelect(asset.id)}>Show asset on map</button>
        </div>}
        {tab === "Overview" && <>
          <div className="nx-current-heading"><h3>Current simulated state</h3><span className="nx-state"><i className="nx-dot" data-tone={state.tone} />{state.label}</span></div>
          <dl className="nx-facts">
            <div><dt>Asset ID</dt><dd>{asset.id}</dd></div>
            <div><dt>Criticality</dt><dd>{asset.critical ? "Critical" : "Standard"}</dd></div>
            {device && <>
              <div><dt>Configured capacity</dt><dd>{pct(device.condition)}</dd></div>
              <div><dt>Active controls</dt><dd>{device.policies.length ? device.policies.map(title).join(", ") : "None"}</dd></div>
              <div><dt>Latest simulated event</dt><dd><Timestamp value={latest?.time} /></dd></div>
            </>}
            {asset.type === "service" && <>
              <div><dt>Health readback</dt><dd>{health === undefined ? "Unavailable" : pct(health)}</dd></div>
              <div><dt>Minimum service health</dt><dd>{asset.threshold === undefined ? "Unavailable" : pct(asset.threshold)}</dd></div>
            </>}
          </dl>
          {forecast && <ForecastEvidence forecast={forecast} horizon={horizon} asset={asset} current={health}
            relatedServices={downstream} incidents={linked} onSelect={onSelect} />}
          {connected.length > 0 && <RelatedAssets heading="Modeled gateway paths"
            entries={connected.map((edge) => edge.source === asset.id ? edge.target : edge.source)}
            direct={connected} onSelect={onSelect} />}
        </>}
        {tab === "Relationships" && <>
          <p>Providers support downstream services. Redundant inputs are alternatives supplied by the model.</p>
          <RelatedAssets heading="Upstream providers" entries={upstream} direct={inputs} onSelect={onSelect} />
          <RelatedAssets heading="Downstream services" entries={downstream} direct={outputs} onSelect={onSelect} />
        </>}
        {tab === "Alerts" && <>
          <h3>Related alerts</h3>
          <LinkedAlerts scope={asset.type === "device" ? "device" : "service"} id={asset.id}
            revision={linked.length ? Math.max(...linked.map((row) => row.last_sample)) : undefined} />
        </>}
        {tab === "Incidents" && <IncidentRecords incidents={linked} onInvestigate={onInvestigate} />}
        {tab === "Telemetry" && (device ? <Telemetry device={asset.id} revision={latest?.id} /> : <>
          <h3>Service telemetry</h3><p>Stored telemetry belongs to devices. Service health comes from simulator readback.</p>
          <RelatedAssets heading="Upstream devices" entries={upstream.filter((id) => snap.devices.some((row) => row.id === id))}
            direct={inputs} onSelect={onSelect} />
        </>)}
      </div>
    </>
  );
}
