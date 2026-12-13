import { useEffect, useState } from "react";
import {
  deleteConversation, listConversations, type ConversationInfo,
} from "../../apiRenovation";

interface Props {
  token: string;
  currentId: string;
  busy: boolean;
  onOpen: (id: string) => Promise<void>;
  onNew: () => void;
  onDeleted: (id: string) => void;
}

const when = (iso: string) =>
  new Date(iso).toLocaleString("he-IL", { dateStyle: "short", timeStyle: "short" });

/** Every saved conversation. They stay until the user deletes them here. */
export function HistoryPanel({ token, currentId, busy, onOpen, onNew, onDeleted }: Props) {
  const [items, setItems] = useState<ConversationInfo[] | null>(null);
  const [query, setQuery] = useState("");
  const [confirming, setConfirming] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listConversations(token).then(setItems).catch((e: Error) => setError(e.message));
  }, [token]);

  async function guarded(action: () => Promise<void>) {
    setWorking(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "הפעולה לא הצליחה.");
    } finally {
      setWorking(false);
    }
  }

  const remove = (id: string) => guarded(async () => {
    await deleteConversation(token, id);
    setItems((prev) => prev?.filter((c) => c.id !== id) ?? null);
    setConfirming(null);
    onDeleted(id);
  });

  const off = busy || working;
  const shown = (items ?? []).filter((c) => c.title.includes(query.trim()));

  return (
    <div className="rn-page">
      <h2>שיחות קודמות</h2>
      <p className="rn-muted">
        כל שיחה נשמרת לבד במחשב הזה, עם התשובות, המחירים והקישורים, עד שמוחקים אותה כאן.
      </p>
      <div className="rn-actions">
        <button className="rn-btn" onClick={onNew} disabled={off}>שיחה חדשה</button>
        {busy && <span className="rn-muted">אפשר לעבור שיחה כשהחיפוש הנוכחי יסתיים.</span>}
      </div>
      {error && <p className="rn-error" role="alert">{error}</p>}
      {items && items.length > 6 && (
        <input className="rn-find" type="search" value={query} aria-label="חיפוש בשיחות"
          placeholder="חיפוש לפי שם השיחה" onChange={(e) => setQuery(e.target.value)} />
      )}
      {items?.length === 0 && <p>עדיין אין שיחות שמורות. השאלה הראשונה תישמר כאן.</p>}
      {items && items.length > 0 && shown.length === 0 && <p>אין שיחה בשם הזה.</p>}

      {shown.length > 0 && (
        <ul className="rn-docs">
          {shown.map((c) => (
            <li key={c.id}>
              <div className="rn-saved">
                <span className="rn-item">{c.title}</span>
                <span className="rn-muted">
                  {when(c.updated)}, {c.count === 1 ? "שאלה אחת" : `${c.count} שאלות`}
                  {c.id === currentId && ", פתוחה עכשיו"}
                </span>
              </div>
              <div className="rn-actions">
                {confirming === c.id ? (
                  <>
                    <span>למחוק? אי אפשר לשחזר.</span>
                    <button className="rn-btn" onClick={() => remove(c.id)} disabled={off}>
                      כן, למחוק
                    </button>
                    <button className="rn-btn rn-btn--quiet" onClick={() => setConfirming(null)}>
                      לא
                    </button>
                  </>
                ) : (
                  <>
                    <button className="rn-btn rn-btn--quiet" disabled={off}
                      aria-label={`פתיחת השיחה: ${c.title}`}
                      onClick={() => guarded(() => onOpen(c.id))}>
                      פתיחה
                    </button>
                    <button className="rn-btn rn-btn--quiet" disabled={off}
                      aria-label={`מחיקת השיחה: ${c.title}`} onClick={() => setConfirming(c.id)}>
                      מחיקה
                    </button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
