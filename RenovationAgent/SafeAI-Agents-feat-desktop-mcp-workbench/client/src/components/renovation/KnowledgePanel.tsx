import { useEffect, useState } from "react";
import {
  decideKnowledge, draftKnowledge, forgetLearned, getKnowledge,
  type DraftResult, type KnowledgeDoc, type LearnedDoc,
} from "../../apiRenovation";
import { formatDate, isWebUrl, siteName } from "../../renovationUtils";
import { Md } from "./Md";

interface Props {
  token: string;
  refreshDays: number;
}

function Sources({ urls }: { urls: string[] }) {
  return (
    <p className="rn-muted">
      מקורות:{" "}
      {urls.map((s, i) => (
        <span key={s}>
          {i > 0 && ", "}
          {isWebUrl(s)
            ? <a href={s} target="_blank" rel="noopener noreferrer">{siteName(s)}</a>
            : s}
        </span>
      ))}
    </p>
  );
}

/** Knowledge base status, and a web refresh that is saved only after the user approves. */
export function KnowledgePanel({ token, refreshDays }: Props) {
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [learned, setLearned] = useState<LearnedDoc[]>([]);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [draft, setDraft] = useState<DraftResult | null>(null);
  const [busy, setBusy] = useState<"draft" | "decide" | "forget" | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getKnowledge(token).then((k) => { setDocs(k.docs); setLearned(k.learned ?? []); })
      .catch((e: Error) => setError(e.message));
  }, [token]);

  const anyStale = docs.some((d) => d.stale);

  async function guarded(kind: "draft" | "decide" | "forget", action: () => Promise<void>) {
    setBusy(kind);
    setError(null);
    setMessage(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "הפעולה לא הצליחה.");
    } finally {
      setBusy(null);
    }
  }

  const prepare = () => guarded("draft", async () => {
    const result = await draftKnowledge(token, !anyStale);
    setDraft(result.run_id ? result : null);
    if (!result.run_id) {
      setMessage(result.skipped.length
        ? `לא הוכן עדכון. ${result.skipped.join(" ")}`
        : "אין נושאים שדורשים עדכון.");
    }
  });

  const decide = (approve: boolean) => guarded("decide", async () => {
    if (!draft?.run_id) return;
    const { written } = await decideKnowledge(token, draft.run_id, approve);
    setDraft(null);
    setMessage(approve ? `עודכן במאגר: ${written.join(", ")}` : "העדכון בוטל. שום דבר לא השתנה.");
    setDocs((await getKnowledge(token)).docs);
  });

  const forget = (doc: LearnedDoc) => guarded("forget", async () => {
    await forgetLearned(token, doc.id);
    setLearned((prev) => prev.filter((d) => d.id !== doc.id));
    setConfirming(null);
    setMessage(`נמחק מהמאגר: ${doc.title}`);
  });

  return (
    <div className="rn-page">
      <h2>מאגר הידע</h2>
      <p className="rn-muted">
        מכאן העוזר עונה על שאלות מקצועיות. נושאים שמשתנים, כמו מגמות עיצוב, כדאי לעדכן כל{" "}
        {refreshDays} ימים.
      </p>

      <ul className="rn-docs">
        {docs.map((d) => (
          <li key={d.title}>
            <span className="rn-item">{d.title}</span>
            <span className={d.stale ? "rn-stale" : "rn-muted"}>
              {d.stale ? "כדאי לעדכן" : d.volatile ? "מתעדכן" : "ידע קבוע"}, {formatDate(d.updated)}
            </span>
          </li>
        ))}
      </ul>

      <h3>מה שנלמד מהשאלות שלך</h3>
      <p className="rn-muted">
        כשהמאגר לא יודע לענות והתשובה נמצאת ברשת, הידע הקבוע שבה נשמר כאן לבד. מחירים, חנויות
        ודגמים לא נשמרים.
      </p>
      {learned.length > 0 ? (
        <ul className="rn-docs rn-docs--learned">
          {learned.map((d) => (
            <li key={d.id}>
              <details className="rn-draft">
                <summary>
                  {d.title} <span className="rn-muted">{formatDate(d.updated)}</span>
                </summary>
                <p className="rn-muted">השאלה: {d.question}</p>
                <Md text={d.content} />
                <Sources urls={d.sources} />
                <div className="rn-actions">
                  {confirming === d.id ? (
                    <>
                      <span>למחוק את הנושא? אי אפשר לשחזר אותו.</span>
                      <button className="rn-btn" onClick={() => forget(d)} disabled={busy !== null}>
                        כן, למחוק
                      </button>
                      <button className="rn-btn rn-btn--quiet" onClick={() => setConfirming(null)}>
                        לא
                      </button>
                    </>
                  ) : (
                    <button className="rn-btn rn-btn--quiet" onClick={() => setConfirming(d.id)}>
                      מחיקה מהמאגר
                    </button>
                  )}
                </div>
              </details>
            </li>
          ))}
        </ul>
      ) : <p>עדיין לא נלמד שום דבר חדש.</p>}

      {error && <p className="rn-error" role="alert">{error}</p>}
      {message && <p className="rn-ok" role="status">{message}</p>}

      {!draft && (
        <div className="rn-actions">
          <button className="rn-btn" onClick={prepare} disabled={busy !== null}>
            {busy === "draft" ? "מחפשים מידע חדש ברשת…" : "הכנת עדכון מהרשת"}
          </button>
          <span className="rn-muted">שום דבר לא נשמר לפני אישור.</span>
        </div>
      )}

      {draft && (
        <section className="rn-approve" aria-labelledby="rn-approve-title">
          <h3 id="rn-approve-title">לשמור את העדכון במאגר?</h3>
          <p className="rn-muted">הנוסח החדש יחליף את הנוסח הקיים של הנושאים האלה.</p>
          {draft.drafts.map((d) => (
            <details key={d.title} className="rn-draft">
              <summary>{d.title}</summary>
              <Md text={d.content} />
              <Sources urls={d.sources} />
            </details>
          ))}
          {draft.skipped.length > 0 && <p className="rn-muted">דילוגים: {draft.skipped.join(" ")}</p>}
          <div className="rn-actions">
            <button className="rn-btn" onClick={() => decide(true)} disabled={busy !== null}>
              כן, לשמור
            </button>
            <button className="rn-btn rn-btn--quiet" onClick={() => decide(false)}
              disabled={busy !== null}>
              לא, לבטל
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
