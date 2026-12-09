import { useState } from "react";
import { ClipboardPenLine } from "lucide-react";
import {
  AnalystActor,
  Classification,
  CommandResult,
  Incident,
  classificationLabels,
  title,
} from "./types";

type Decision = Exclude<Classification, "unclassified">;
type CaseAction = "claim" | "classify" | "note" | "escalate" | "resolve";

export function CaseWorkflow({
  incident,
  actor,
  busy,
  command,
}: {
  incident: Incident;
  actor: AnalystActor | null;
  busy: boolean;
  command: (path: string, body?: object) => Promise<CommandResult | null>;
}) {
  const [classification, setClassification] = useState<Decision | "">("");
  const [note, setNote] = useState("");
  const record = incident.case;
  if (!record) return null;

  const owner = Boolean(actor && record.assignee === actor.username);
  const open = record.status !== "resolved";
  const trimmedNote = note.trim();

  async function update(action: CaseAction, fields?: { classification?: Decision; note?: string }) {
    if (!record) return;
    const submittedNote = fields?.note;
    const submittedClassification = fields?.classification;
    const result = await command("incidents/" + incident.id + "/case", {
      action,
      version: record.version,
      ...fields,
    });
    if (result && submittedNote) {
      setNote((current) => current.trim() === submittedNote ? "" : current);
    }
    if (result && submittedClassification) {
      setClassification((current) => current === submittedClassification ? "" : current);
    }
  }

  return (
    <section className="panel case-workflow" aria-labelledby="case-workflow-heading">
      <h2 id="case-workflow-heading" tabIndex={-1}><ClipboardPenLine size={16} aria-hidden="true" />Case workflow</h2>
      <dl className="case-workflow-summary">
        <div><dt>Case status</dt><dd>{title(record.status)}</dd></div>
        <div><dt>Assigned to</dt><dd>{record.assignee ?? "Unassigned"}</dd></div>
        <div><dt>Classification</dt><dd>{classificationLabels[record.classification]}</dd></div>
      </dl>

      {actor && record.status === "new" && !record.assignee && (
        <button className="primary" disabled={busy} onClick={() => void update("claim")}>
          Claim case
        </button>
      )}
      {open && record.assignee && !owner && (
        <p>This case is assigned to {record.assignee}.</p>
      )}
      {owner && open && (
        <>
          <div className="case-classification">
            <label>
              Classification
              <select
                value={classification || (record.classification === "unclassified" ? "" : record.classification)}
                onChange={(event) => setClassification(event.target.value as Decision | "")}
              >
                <option value="" disabled>Choose a classification</option>
                <option value="threat">{classificationLabels.threat}</option>
                <option value="benign" disabled={incident.lease_active}>{classificationLabels.benign}</option>
                <option value="false_positive" disabled={incident.lease_active}>{classificationLabels.false_positive}</option>
              </select>
            </label>
            <button
              disabled={busy || !classification || classification === record.classification}
              onClick={() => {
                if (classification) void update("classify", { classification });
              }}
            >
              Save classification
            </button>
          </div>
          <label className="case-text-field">
            Case note
            <textarea
              value={note}
              maxLength={2000}
              rows={3}
              onChange={(event) => setNote(event.target.value)}
              placeholder="Record findings or explain a handoff or resolution."
            />
          </label>
          <div className="actions">
            <button disabled={busy || !trimmedNote} onClick={() => void update("note", { note: trimmedNote })}>
              Add note
            </button>
            {actor?.role === "analyst" && record.status === "investigating" && (
              <button
                disabled={busy || !trimmedNote}
                onClick={() => void update("escalate", { note: trimmedNote })}
              >
                Escalate to lead
              </button>
            )}
            <button
              disabled={busy || !trimmedNote || incident.lease_active || record.classification === "unclassified"}
              onClick={() => void update("resolve", { note: trimmedNote })}
            >
              Resolve case
            </button>
          </div>
          {incident.lease_active && <p>Release the active control in Playbooks before resolving or reclassifying this case.</p>}
        </>
      )}
    </section>
  );
}
