import type { Turn } from "../../apiRenovation";
import { formatUsd, isWebUrl, siteName, splitPriceAnswer } from "../../renovationUtils";
import { Md } from "./Md";
import { PriceTable } from "./PriceTable";
import { Steps } from "./Steps";

/** One assistant reply: text, price table, then the folded "how I got here" details. */
export function Answer({ turn, onRetry, onShowKnowledge }: {
  turn: Turn;
  onRetry: () => void;
  onShowKnowledge: () => void;
}) {
  if (turn.error) {
    return (
      <div className="rn-answer rn-answer--error" role="alert">
        <p>{turn.error}</p>
        <button className="rn-btn rn-btn--quiet" onClick={onRetry}>לנסות שוב</button>
      </div>
    );
  }
  const r = turn.result;
  if (!r) return <div className="rn-answer"><Steps trace={turn.trace} live /></div>;

  const offers = r.offers ?? [];
  const text = r.final_answer || "לא התקבלה תשובה. אפשר לנסח את הבקשה אחרת ולנסות שוב.";
  const { before, after } = offers.length ? splitPriceAnswer(text) : { before: text, after: "" };
  const sources = r.sources ?? [];

  return (
    <div className={`rn-answer ${r.route === "excluded" ? "rn-answer--notice" : ""}`}>
      <Md text={before} />
      {offers.length > 0 && <PriceTable offers={offers} product={r.product_query || turn.question} />}
      {after.trim() && <Md text={after} />}
      {r.learned && (
        <p className="rn-learned">
          <span><strong>נשמר במאגר הידע:</strong> {r.learned.title}</span>
          <button onClick={onShowKnowledge}>צפייה או מחיקה</button>
        </p>
      )}
      <div className="rn-meta">
        {sources.length > 0 && (
          <details className="rn-fold">
            <summary>{sources.length === 1 ? "מקור אחד" : `${sources.length} מקורות`}</summary>
            <ul className="rn-sources">
              {sources.map((s) => (
                <li key={s}>
                  {isWebUrl(s)
                    ? <a href={s} target="_blank" rel="noopener noreferrer">{siteName(s)}</a>
                    : s}
                </li>
              ))}
            </ul>
          </details>
        )}
        <Steps trace={turn.trace} />
        {turn.cost && turn.cost.total_actual > 0 && (
          <span>עלות: {formatUsd(turn.cost.total_actual)}</span>
        )}
      </div>
    </div>
  );
}
