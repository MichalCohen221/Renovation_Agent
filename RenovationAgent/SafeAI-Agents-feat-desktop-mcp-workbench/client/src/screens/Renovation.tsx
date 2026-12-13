import { useCallback, useEffect, useRef, useState } from "react";
import {
  ask, getCost, getInfo, getSummary, listConversations, loadConversation, loadWorkspace,
  saveConversation, saveWorkspace,
  type HistoryTurn, type ListState, type RenovationInfo, type Turn, type UsageByNode,
  type Workspace,
} from "../apiRenovation";
import { Answer } from "../components/renovation/Answer";
import { CostPanel } from "../components/renovation/CostPanel";
import { HistoryPanel } from "../components/renovation/HistoryPanel";
import { KnowledgePanel } from "../components/renovation/KnowledgePanel";
import { ProductPicker } from "../components/renovation/ProductPicker";
import { ShoppingList } from "../components/renovation/ShoppingList";
import { addUsage, answerForHistory, downloadConversation } from "../renovationUtils";
import type { NodeEvent } from "../types";
import { useAutosave } from "../useAutosave";
import "../renovation.css";

interface Props {
  token: string;
  onBack: () => void;
  onLogout: () => void;
}

const TABS = [
  { id: "chat", label: "חיפוש ושאלות" },
  { id: "history", label: "שיחות קודמות" },
  { id: "list", label: "רשימת קניות" },
  { id: "knowledge", label: "מאגר הידע" },
  { id: "cost", label: "עלות ושימוש" },
] as const;
const NO_USAGE: UsageByNode = {};
type Tab = (typeof TABS)[number]["id"];

/** `dirty` marks a change that still has to be saved (opening a saved one is not a change). */
interface Conversation { id: string; turns: Turn[]; dirty: boolean }
interface Work extends Workspace { dirty: boolean }

const emptyConversation = (): Conversation =>
  ({ id: crypto.randomUUID(), turns: [], dirty: false });

/** A question whose answer never arrived (the screen was closed) can be asked again. */
const restored = (id: string, turns: Turn[]): Conversation => ({
  id,
  dirty: false,
  turns: turns.map((t) => (t.result || t.error ? t
    : { ...t, error: "החיפוש נקטע לפני שהתקבלה תשובה." })),
});

/** The renovation assistant: product picker + conversation, shopping list, knowledge, cost. */
export function Renovation({ token, onBack, onLogout }: Props) {
  const [info, setInfo] = useState<RenovationInfo | null>(null);
  const [infoError, setInfoError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("chat");
  const [convo, setConvo] = useState(emptyConversation);
  const turns = convo.turns;
  const [work, setWork] = useState<Work>({ dirty: false });
  const [loaded, setLoaded] = useState(false);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const cancel = useRef<() => void>(() => {});
  const lastTurn = useRef<HTMLLIElement>(null);

  useEffect(() => {
    getInfo(token).then(setInfo).catch((e: Error) => setInfoError(e.message));
  }, [token]);

  // continue where the user stopped: the last conversation, the list and the usage
  useEffect(() => {
    let current = true;
    (async () => {
      try {
        const [saved, conversations] = await Promise.all([
          loadWorkspace(token), listConversations(token)]);
        const last = conversations[0];
        const before = last ? await loadConversation(token, last.id) : null;
        if (!current) return;
        setWork({ ...saved, dirty: false });
        if (before) setConvo(restored(last.id, before));
        setLoaded(true);
      } catch (e) {
        if (current) setInfoError(e instanceof Error ? e.message : "טעינת השיחות לא הצליחה.");
      }
    })();
    return () => { current = false; };
  }, [token]);

  const { schedule: scheduleConvo, flush: flushConvo, error: convoError } = useAutosave(
    useCallback((c: Conversation) => saveConversation(token, c.id, c.turns), [token]));
  const { schedule: scheduleWork, flush: flushWork, error: workError } = useAutosave(
    useCallback((w: Work) => saveWorkspace(token, { list: w.list, usage: w.usage }), [token]));
  useEffect(() => { if (convo.dirty) scheduleConvo(convo); }, [convo, scheduleConvo]);
  useEffect(() => { if (work.dirty) scheduleWork(work); }, [work, scheduleWork]);
  const saveError = convoError ?? workError;

  const setTurns = (change: (prev: Turn[]) => Turn[]) =>
    setConvo((c) => ({ ...c, turns: change(c.turns), dirty: true }));

  /** Leave the open conversation only after it is saved. */
  async function openConversation(id: string) {
    if (id !== convo.id) {
      if (!(await flushConvo())) return;
      setConvo(restored(id, await loadConversation(token, id)));
    }
    setTab("chat");
  }

  async function newConversation() {
    if (!(await flushConvo())) return;
    setConvo(emptyConversation());
    setTab("chat");
  }

  // bring the new question to the top of the view; the answer then grows below it
  useEffect(() => {
    lastTurn.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [convo.id, turns.length]);

  const patch = (id: number, p: Partial<Turn>) =>
    setTurns((prev) => prev.map((t) => (t.id === id ? { ...t, ...p } : t)));

  const onUsage = (u: UsageByNode) =>
    setWork((w) => ({ ...w, usage: addUsage(w.usage ?? {}, u), dirty: true }));
  const onList = useCallback(
    (list: ListState) => setWork((w) => ({ ...w, list, dirty: true })), []);

  async function send(raw: string) {
    const question = raw.trim();
    if (!question || busy || !loaded) return;
    const id = Math.max(0, ...turns.map((t) => t.id)) + 1;
    const history: HistoryTurn[] = turns
      .filter((t) => t.result?.final_answer && !t.result.blocked && !t.result.error)
      .flatMap((t): HistoryTurn[] => [
        { role: "user", content: t.question },
        { role: "assistant", content: answerForHistory(t.result!) },
      ])
      .slice(-12);
    setInput("");
    setBusy(true);
    setTurns((prev) => [...prev, { id, question, trace: [] }]);

    const trace: NodeEvent[] = [];
    const run = ask(token, question, history, (ev) => {
      trace.push(ev);
      patch(id, { trace: [...trace] });
    });
    cancel.current = run.cancel;
    try {
      const result = await run.result;
      patch(id, { result });
      const used = result.usage_by_node ?? {};
      if (Object.keys(used).length) {
        onUsage(used);
        if (!info?.demo) getCost(token, used).then((cost) => patch(id, { cost })).catch(() => {});
      }
    } catch (e) {
      patch(id, { error: e instanceof Error ? e.message : "משהו השתבש. אפשר לנסות שוב." });
    } finally {
      setBusy(false);
    }
  }

  /** The flooring notice is fixed text, so it needs no model call. */
  function showExcluded() {
    if (!info || busy || !loaded) return;
    setTurns((prev) => [...prev, {
      id: Math.max(0, ...prev.map((t) => t.id)) + 1,
      question: "ריצוף וחיפוי קירות",
      trace: [],
      result: { route: "excluded", final_answer: info.excluded_notice },
    }]);
  }

  async function exportSummary() {
    const done = turns
      .filter((t) => t.result?.final_answer)
      .map((t) => ({ question: t.question, answer: t.result!.final_answer! }));
    setExporting(true);
    const summary = await getSummary(token, done).catch(() => "");
    downloadConversation(done, summary);
    setExporting(false);
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send(input);
    }
  }

  return (
    <div className="rn">
      <header className="rn-top">
        <h1>עוזר השיפוץ</h1>
        <nav aria-label="מסכים">
          {TABS.map((t) => (
            <button key={t.id} aria-current={tab === t.id ? "page" : undefined}
              onClick={() => setTab(t.id)}>
              {t.label}
            </button>
          ))}
        </nav>
        <div className="rn-account">
          <button onClick={onBack}>סוכנים נוספים</button>
          <button onClick={onLogout}>יציאה</button>
        </div>
      </header>

      {info?.demo && (
        <p className="rn-banner">
          מצב הדגמה: המחירים והתשובות הם דוגמאות בלבד. לחיפוש אמיתי צריך מפתח OpenRouter בקובץ{" "}
          <bdi>.env</bdi>
        </p>
      )}
      {infoError && <p className="rn-banner rn-banner--error" role="alert">{infoError}</p>}

      {saveError && (
        <p className="rn-banner rn-banner--error" role="alert">
          השינויים האחרונים עוד לא נשמרו. {saveError}{" "}
          <button className="rn-retry" onClick={() => { void flushConvo(); void flushWork(); }}>
            לנסות לשמור שוב
          </button>
        </p>
      )}

      {/* chat and list stay mounted, so a running search survives switching tabs */}
      <main className="rn-chat" hidden={tab !== "chat"}>
        <ProductPicker categories={info?.categories ?? []} busy={busy}
          onSearch={send} onExcluded={showExcluded} />

        <section className="rn-talk" aria-label="שיחה">
          {turns.length > 0 && (
            <div className="rn-talk-bar">
              <button onClick={exportSummary}
                disabled={busy || exporting || !turns.some((t) => t.result)}>
                {exporting ? "מכינים תקציר…" : "הורדת תקציר"}
              </button>
              <button onClick={newConversation} disabled={busy}>שיחה חדשה</button>
            </div>
          )}

          <div className="rn-scroller">
            {turns.length === 0 ? (
              <div className="rn-empty">
                <h2>מה משפצים?</h2>
                <p>בוחרים מוצר מהרשימה, או כותבים למטה כל שאלה על שיפוץ הבית. למשל:</p>
                <ul>
                  {(info?.examples ?? []).map((ex) => (
                    <li key={ex}><button onClick={() => send(ex)}>{ex}</button></li>
                  ))}
                </ul>
              </div>
            ) : (
              <ol className="rn-turns">
                {turns.map((t, i) => (
                  <li key={t.id} ref={i === turns.length - 1 ? lastTurn : undefined}>
                    <p className="rn-question">{t.question}</p>
                    <Answer turn={t} onRetry={() => send(t.question)}
                      onShowKnowledge={() => setTab("knowledge")} />
                  </li>
                ))}
              </ol>
            )}
          </div>

          <form className="rn-composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
            <label className="rn-sr" htmlFor="rn-input">שאלה או מוצר לחיפוש</label>
            <textarea id="rn-input" rows={2} value={input} maxLength={2000}
              onChange={(e) => setInput(e.target.value)} onKeyDown={onKey}
              placeholder="למשל: כמה עולה ארון אמבטיה תלוי ברוחב 80?" />
            {busy
              ? <button type="button" className="rn-btn" onClick={() => cancel.current()}>עצירה</button>
              : <button className="rn-btn" disabled={!input.trim() || !loaded}>שליחה</button>}
          </form>
        </section>
      </main>

      <div className="rn-panel" hidden={tab !== "list"}>
        {loaded && (
          <ShoppingList token={token} onUsage={onUsage} saved={work.list} onChange={onList} />
        )}
      </div>
      {tab === "history" && (
        <div className="rn-panel">
          <HistoryPanel token={token} currentId={convo.id} busy={busy} onOpen={openConversation}
            onNew={newConversation}
            onDeleted={(id) => { if (id === convo.id) setConvo(emptyConversation()); }} />
        </div>
      )}
      {tab === "knowledge" && (
        <div className="rn-panel">
          <KnowledgePanel token={token} refreshDays={info?.refresh_days ?? 120} />
        </div>
      )}
      {tab === "cost" && (
        <div className="rn-panel">
          <CostPanel token={token} usage={work.usage ?? NO_USAGE} demo={info?.demo ?? false} />
        </div>
      )}
    </div>
  );
}
