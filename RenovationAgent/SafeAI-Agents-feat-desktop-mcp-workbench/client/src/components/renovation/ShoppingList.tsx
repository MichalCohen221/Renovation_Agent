import { useEffect, useRef, useState } from "react";
import { ask, type ListRow as Row, type ListState, type UsageByNode } from "../../apiRenovation";
import {
  downloadOffers, formatPrice, MAX_LIST_ITEMS, parseList, readTextFile,
} from "../../renovationUtils";
import { PriceTable } from "./PriceTable";

interface Props {
  token: string;
  onUsage: (usage: UsageByNode) => void;
  saved?: ListState;
  onChange: (list: ListState) => void;
}

const STATUS: Record<Exclude<Row["status"], "done">, string> = {
  waiting: "ממתין",
  running: "מחפשים מחירים…",
  excluded: "ריצוף וחיפוי: בלי מחיר, מומלץ לבקר בחנות פיזית",
  empty: "לא נמצאו מחירים אמינים",
  error: "החיפוש לא הצליח",
};

/** A whole shopping list (typed or from a text file): prices for every line. */
export function ShoppingList({ token, onUsage, saved, onChange }: Props) {
  const [text, setText] = useState(saved?.text ?? "");
  // a search that was cut off by closing the screen is not running any more
  const [rows, setRows] = useState<Row[]>(() => (saved?.rows ?? []).map((r) =>
    r.status === "running" || r.status === "waiting"
      ? { ...r, status: "error", note: "לא חופש, המסך נסגר באמצע" } : r));
  const [running, setRunning] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const stopped = useRef(false);
  const cancel = useRef<() => void>(() => {});

  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    onChange({ text, rows });
  }, [text, rows, onChange]);

  const parsed = parseList(text);
  const items = parsed.slice(0, MAX_LIST_ITEMS);

  async function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setFileError(null);
    if (file.size > 200_000) {
      setFileError("הקובץ גדול מדי. צריך קובץ טקסט עם מוצר אחד בכל שורה.");
      return;
    }
    const content = await readTextFile(file);
    if (content.includes("\0") || !parseList(content).length) {
      setFileError("לא נמצאה רשימה בקובץ. צריך קובץ טקסט (txt) עם מוצר אחד בכל שורה.");
      return;
    }
    setText(content);
  }

  async function run() {
    stopped.current = false;
    setRunning(true);
    setRows(items.map((item) => ({ item, status: "waiting", offers: [] })));
    const patch = (i: number, p: Partial<Row>) =>
      setRows((prev) => prev.map((r, j) => (j === i ? { ...r, ...p } : r)));

    for (let i = 0; i < items.length && !stopped.current; i++) {
      patch(i, { status: "running" });
      const search = ask(token, `כמה עולה ${items[i]}`.slice(0, 500), [], () => {});
      cancel.current = search.cancel;
      try {
        const r = await search.result;
        onUsage(r.usage_by_node ?? {});
        const offers = r.offers ?? [];
        patch(i, {
          offers,
          status: r.route === "excluded" ? "excluded" : offers.length ? "done" : "empty",
          note: r.error ?? (r.route === "out_of_scope" ? "לא נראה כמו מוצר לשיפוץ" : undefined),
        });
      } catch (err) {
        patch(i, { status: "error", note: err instanceof Error ? err.message : undefined });
      }
    }
    if (stopped.current) {
      setRows((prev) => prev.map((r) => (r.status === "waiting" ? { ...r, note: "לא חופש" } : r)));
    }
    setRunning(false);
  }

  function stop() {
    stopped.current = true;
    cancel.current();
  }

  const found = rows.filter((r) => r.offers.length);
  const total = found.reduce((sum, r) => sum + (r.offers[0].total ?? r.offers[0].price), 0);
  const noDelivery = found.filter((r) => r.offers[0].total == null).length;

  return (
    <div className="rn-page">
      <h2>רשימת קניות</h2>
      <p className="rn-muted">
        כותבים מוצר אחד בכל שורה, או בוחרים קובץ טקסט. העוזר יחפש מחירים לכל המוצרים, עד{" "}
        {MAX_LIST_ITEMS} בכל פעם.
      </p>
      <label className="rn-sr" htmlFor="rn-list">הרשימה</label>
      <textarea id="rn-list" className="rn-list-input" rows={7} value={text} disabled={running}
        onChange={(e) => setText(e.target.value)}
        placeholder={"אמבטיה אקרילית 170\nברז פרח לכיור\nלוח גבס ירוק"} />
      {fileError && <p className="rn-error" role="alert">{fileError}</p>}
      {parsed.length > MAX_LIST_ITEMS && (
        <p className="rn-error">ברשימה {parsed.length} מוצרים. יחופשו {MAX_LIST_ITEMS} הראשונים.</p>
      )}
      <div className="rn-actions">
        {running
          ? <button className="rn-btn" onClick={stop}>עצירה</button>
          : (
            <button className="rn-btn" onClick={run} disabled={!items.length}>
              {items.length > 1 ? `חיפוש מחירים ל-${items.length} מוצרים` : "חיפוש מחירים"}
            </button>
          )}
        <label className={`rn-btn rn-btn--quiet ${running ? "off" : ""}`}>
          בחירת קובץ
          <input type="file" accept=".txt,.csv,text/plain" className="rn-sr" onChange={onFile}
            disabled={running} />
        </label>
      </div>

      {rows.length > 0 && (
        <ul className="rn-list" aria-live="polite">
          {rows.map((r) => (
            <li key={r.item} className={r.status}>
              {r.status === "done" ? (
                <details>
                  <summary>
                    <span className="rn-item">{r.item}</span>
                    <span>
                      <strong>{formatPrice(r.offers[0].total ?? r.offers[0].price)}</strong>
                      {r.offers[0].total == null ? " לפני הובלה" : " כולל הובלה"}
                      {r.offers[0].size_match === "different" && ", מידה אחרת"}
                      {", "}{r.offers.length === 1 ? "הצעה אחת" : `${r.offers.length} הצעות`}
                    </span>
                  </summary>
                  <PriceTable offers={r.offers} product={r.item} showSave={false} />
                </details>
              ) : (
                <div className="rn-row">
                  <span className="rn-item">{r.item}</span>
                  <span>{r.note ?? STATUS[r.status]}</span>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {found.length > 0 && !running && (
        <div className="rn-total">
          <p>
            סכום ההצעות המובילות: <strong>{formatPrice(total)}</strong>{" "}
            <span className="rn-muted">
              ({found.length} מתוך {rows.length} מוצרים, יחידה אחת מכל מוצר
              {noDelivery > 0 ? `, ב-${noDelivery} מהם מחיר ההובלה לא ידוע ולא נכלל` : ", כולל הובלה"})
            </span>
          </p>
          <button className="rn-btn rn-btn--quiet"
            onClick={() => downloadOffers(rows.flatMap((r) =>
              r.offers.map((o) => ({ ...o, product: r.item }))))}>
            שמירת כל המחירים ל-Excel
          </button>
        </div>
      )}
    </div>
  );
}
