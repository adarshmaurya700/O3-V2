import { ArrowUpRight, Network } from "lucide-react";
import { assetName, assetState, networkPaths } from "./network-model";
import { NetworkIcon } from "./network-icons";
import { type Graph, type Snap, pct } from "./types";
import "./network-overview.css";

export function NetworkOverview({ graph, snap, onOpen }: {
  graph: Graph;
  snap: Snap;
  onOpen: () => void;
}) {
  const paths = networkPaths(graph);
  const backbone = graph.nodes.find((asset) => asset.id === "backbone");
  const health = snap.services.backbone;
  return (
    <section className="panel network-preview" aria-label="Network overview">
      <div className="panelhead">
        <h2><Network /> Network overview</h2>
        <button className="link" onClick={onOpen}>Open Network Explorer <ArrowUpRight size={14} /></button>
      </div>
      <div className="network-preview-body" role="region" aria-label="Network diagram">
        {backbone && paths.length > 0 ? (
          <div className="network-preview-paths">
            <ul aria-label="Modeled gateway inputs">
              {paths.map((path) => {
                const device = snap.devices.find((row) => row.id === path.source);
                return (
                  <li key={path.source} className={path.redundant ? "is-redundant" : undefined}>
                    <NetworkIcon name={path.source} size={15} />
                    <span>{assetName(path.source, device)}</span>
                  </li>
                );
              })}
            </ul>
            <div className="network-preview-backbone">
              <NetworkIcon name="backbone" size={18} />
              <span>
                <strong>{assetName(backbone.id)}</strong>
                <small>{health === undefined ? "Readback unavailable" : "Current " + pct(health)}</small>
              </span>
              <span className="network-preview-dot" data-tone={assetState(backbone, undefined, health, []).tone} aria-hidden="true" />
            </div>
          </div>
        ) : <p>Gateway paths are unavailable in the campus model.</p>}
        <div className="network-preview-summary">
          <strong>{snap.devices.length} devices · {graph.nodes.filter((asset) => asset.type === "service").length} services</strong>
          {paths.length > 0 && <small>{paths.length} modeled gateway {paths.length === 1 ? "path" : "paths"}</small>}
        </div>
      </div>
    </section>
  );
}
