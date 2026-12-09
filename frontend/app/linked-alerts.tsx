import { useEffect, useState } from "react";
import { ArrowUpRight, ChevronLeft, ChevronRight } from "lucide-react";
import { type SocAlert, read, utcTimestamp } from "./types";
import "./linked-alerts.css";

const pageSize = 8;

export function LinkedAlerts({ scope, id, revision, run }: {
  scope: "incident_id" | "device" | "service";
  id: string;
  revision?: number;
  run?: number;
}) {
  const [cursors, setCursors] = useState([0]);
  const [rows, setRows] = useState<SocAlert[] | null>(null);
  const [error, setError] = useState("");
  const after = cursors.at(-1) ?? 0;
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ [scope]: id, after: String(after), limit: String(pageSize + 1) });
    if (run !== undefined) params.set("run", String(run));
    read<SocAlert[]>("alerts?" + params, controller.signal).then((value) => {
      if (!controller.signal.aborted) {
        setRows(value);
        setError("");
      }
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setError(String(failure));
    });
    return () => controller.abort();
  }, [scope, id, after, revision, run]);

  const visible = rows?.slice(0, pageSize) ?? [];
  return <>
    {error ? <p role="alert">{error}</p>
      : !rows ? <p>Loading alerts…</p>
      : !visible.length ? <p>Persisted alert evidence is unavailable for this selection.</p>
      : <ul className="linked-alerts">{visible.map((alert) => <li key={alert.id}>
        <a className="link" href={"#alerts?" + new URLSearchParams({ alert: alert.id, run: String(alert.run) })}>{alert.id} <ArrowUpRight size={13} /></a>
        <span>{alert.title} · {alert.device} · {alert.severity}</span>
        <small>Hybrid score {alert.detection.score.toFixed(3)} · Sample {alert.sample_id}</small>
        <small>Simulated event {utcTimestamp(alert.event_time)}</small>
      </li>)}</ul>}
    {(cursors.length > 1 || (rows?.length ?? 0) > pageSize) && <div className="linked-alert-pages">
      <small>Page {cursors.length}</small>
      <button className="soc-icon" aria-label="Previous linked alerts page" disabled={!rows || cursors.length === 1}
        onClick={() => { setRows(null); setCursors(cursors.slice(0, -1)); }}><ChevronLeft size={14} /></button>
      <button className="soc-icon" aria-label="Next linked alerts page" disabled={!rows || rows.length <= pageSize}
        onClick={() => { setRows(null); setCursors([...cursors, visible[pageSize - 1].seq]); }}><ChevronRight size={14} /></button>
    </div>}
  </>;
}
