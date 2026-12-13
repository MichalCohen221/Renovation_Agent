import { useEffect, useState } from "react";
import { getCost, type CostReport, type UsageByNode } from "../../apiRenovation";
import { formatUsd, STEP_LABELS } from "../../renovationUtils";

interface Props {
  token: string;
  usage: UsageByNode;
  demo: boolean;
}

/** Tokens and cost of everything asked so far, per step. Kept between sessions. */
export function CostPanel({ token, usage, demo }: Props) {
  const [report, setReport] = useState<CostReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const empty = Object.keys(usage).length === 0;

  useEffect(() => {
    if (empty) return;
    let current = true;
    getCost(token, usage)
      .then((r) => { if (current) { setReport(r); setError(null); } })
      .catch((e: Error) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [token, usage, empty]);

  // a paid model with no known price: OpenRouter's price list could not be read
  const unknown = !!report && !demo && report.total_actual === 0
    && report.nodes.some((n) => !n.model.endsWith(":free"));
  const money = (n: number) => (unknown ? "לא ידועה כרגע" : formatUsd(demo ? 0 : n));

  return (
    <div className="rn-page">
      <h2>עלות ושימוש</h2>
      {demo && <p className="rn-muted">במצב הדגמה אין חיוב. מספרי הטוקנים הם הערכה בלבד.</p>}
      {error && <p className="rn-error" role="alert">{error}</p>}
      {empty && <p className="rn-muted">אחרי השאלה הראשונה תופיע כאן העלות שלה.</p>}
      {!empty && report && (
        <>
          <p className="rn-figure">
            <strong>{money(report.total_actual)}</strong>
            <span>עלות מצטברת של כל החיפושים השמורים</span>
          </p>
          {report.total_actual === 0 && (
            <p className="rn-muted">הערכה לפי מחיר ממוצע של מודל בתשלום: {formatUsd(report.total_theoretical)}</p>
          )}
          <div className="rn-scroll">
            <table className="rn-cost">
              <thead>
                <tr>
                  <th scope="col">שלב</th>
                  <th scope="col">טוקנים נכנסים</th>
                  <th scope="col">טוקנים יוצאים</th>
                  <th scope="col">עלות</th>
                </tr>
              </thead>
              <tbody>
                {report.nodes.map((n) => (
                  <tr key={n.node}>
                    <td>{STEP_LABELS[n.node] ?? n.node}</td>
                    <td>{n.input_tokens.toLocaleString("he-IL")}</td>
                    <td>{n.output_tokens.toLocaleString("he-IL")}</td>
                    <td>{money(n.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td>סך הכול</td>
                  <td>{report.input_tokens.toLocaleString("he-IL")}</td>
                  <td>{report.output_tokens.toLocaleString("he-IL")}</td>
                  <td>{money(report.total_actual)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="rn-muted">מודל: <bdi>{report.nodes[0]?.model}</bdi></p>
        </>
      )}
    </div>
  );
}
