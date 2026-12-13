import type { NodeEvent } from "../../types";
import { formatSeconds, toSteps } from "../../renovationUtils";

interface Props {
  trace: NodeEvent[];
  live?: boolean;
}

/** The agent's progress in plain Hebrew: open while it works, folded once it's done. */
export function Steps({ trace, live = false }: Props) {
  const steps = toSteps(trace);
  const list = (
    <ol className="rn-steps">
      {steps.map((s, i) => (
        <li key={i} className={!s.done ? "now" : s.ok ? "done" : "failed"}>
          <span>{s.label}</span>
          {s.ms !== undefined && <time>{formatSeconds(s.ms)}</time>}
        </li>
      ))}
    </ol>
  );
  if (live) {
    return (
      <div role="status" aria-live="polite">
        {steps.length ? list : <p className="rn-muted">מתחברים לעוזר…</p>}
      </div>
    );
  }
  if (!steps.length) return null;
  const total = steps.reduce((sum, s) => sum + (s.ms ?? 0), 0);
  return (
    <details className="rn-fold">
      <summary>{steps.length} שלבים, {formatSeconds(total)}</summary>
      {list}
    </details>
  );
}
