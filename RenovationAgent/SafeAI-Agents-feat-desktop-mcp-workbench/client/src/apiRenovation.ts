// API layer for the renovation assistant screen (core/server/renovation.py + /ws/run).

import { runAgentWS } from "./api";
import type { NodeEvent } from "./types";

const BASE = "http://localhost:8000/renovation";

export interface Category { id: string; name: string; query: string }

export interface RenovationInfo {
  display_name: string;
  categories: Category[];
  examples: string[];
  excluded_notice: string;
  model: string;
  demo: boolean;
  refresh_days: number;
}

export interface Offer {
  title: string;
  store: string;
  price: number;
  url: string;
  checked: boolean; // read on the shop's page just now, not only in a search result
  size: string; // in cm, "" when not stated
  size_match: "" | "exact" | "different" | "unknown"; // "" when no size was requested
  delivery: number | null; // null: not found on the page
  delivery_note: string; // the line on the page that states the fee
  total: number | null;
}

export interface NodeUsage {
  model: string;
  input_tokens: number;
  output_tokens: number;
  cost_usd?: number | null; // as billed by OpenRouter, when reported
}
export type UsageByNode = Record<string, NodeUsage>;

export interface CostReport {
  nodes: (NodeUsage & { node: string; cost_usd: number; theoretical_cost_usd: number })[];
  total_actual: number;
  total_theoretical: number;
  input_tokens: number;
  output_tokens: number;
}

export type Route = "price" | "knowledge" | "excluded" | "out_of_scope";

/** Saved by the agent itself after the web answered a question the base could not. */
export interface LearnedDoc {
  id: string;
  title: string;
  question: string;
  updated: string;
  sources: string[];
  content: string;
}

export interface RunResult {
  learned?: { id: string; title: string };
  final_answer?: string;
  route?: Route;
  product_query?: string;
  offers?: Offer[];
  sources?: string[];
  usage_by_node?: UsageByNode;
  blocked?: boolean;
  error?: string;
}

export interface HistoryTurn { role: "user" | "assistant"; content: string }

export interface KnowledgeDoc {
  title: string;
  volatile: boolean;
  updated: string;
  age_days: number | null;
  stale: boolean;
}

export interface KnowledgeDraft { title: string; content: string; sources: string[] }
export interface DraftResult { run_id: string | null; drafts: KnowledgeDraft[]; skipped: string[] }

const NO_SERVER = "אין חיבור לשרת. כדאי לבדוק שחלון השרת פתוח ולנסות שוב.";

async function request<T>(
  token: string, path: string, body?: unknown, method = body === undefined ? "GET" : "POST",
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method,
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error(NO_SERVER);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data as { detail?: unknown }).detail;
    throw new Error(typeof detail === "string" ? detail : "הפעולה לא הצליחה. אפשר לנסות שוב.");
  }
  return data as T;
}

export const getInfo = (token: string) => request<RenovationInfo>(token, "/info");

export const getCost = (token: string, usage: UsageByNode) =>
  request<CostReport>(token, "/cost", { usage_by_node: usage });

export const getSummary = (token: string, turns: { question: string; answer: string }[]) =>
  request<{ summary: string }>(token, "/summary", { turns }).then((r) => r.summary);

export const getKnowledge = (token: string) =>
  request<{ docs: KnowledgeDoc[]; learned: LearnedDoc[] }>(token, "/knowledge");

export const forgetLearned = (token: string, id: string) =>
  request<unknown>(token, `/knowledge/learned/${encodeURIComponent(id)}`, undefined, "DELETE");

export const draftKnowledge = (token: string, force: boolean) =>
  request<DraftResult>(token, "/knowledge/draft", { force });

export const decideKnowledge = (token: string, runId: string, approve: boolean) =>
  request<{ written: string[] }>(token, "/knowledge/decide", { run_id: runId, approve });

// ── saved conversations ──────────────────────────────────────────────────────

export interface ConversationInfo {
  id: string;
  title: string;
  created: string;
  updated: string;
  count: number;
}

/** One question and what came back for it. */
export interface Turn {
  id: number;
  question: string;
  result?: RunResult;
  error?: string;
  trace: NodeEvent[];
  cost?: CostReport;
}

export interface ListRow {
  item: string;
  status: "waiting" | "running" | "done" | "excluded" | "empty" | "error";
  offers: Offer[];
  note?: string;
}
export interface ListState { text: string; rows: ListRow[] }
export interface Workspace { list?: ListState; usage?: UsageByNode }

/** The agent returns its whole working state. Keep what the screen shows. */
function slim(r: RunResult): RunResult {
  const {
    final_answer, route, product_query, offers, sources, usage_by_node, blocked, error, learned,
  } = r;
  return {
    final_answer, route, product_query, offers, sources, usage_by_node, blocked, error, learned,
  };
}

const conversationPath = (id: string) => `/conversations/${encodeURIComponent(id)}`;

export const listConversations = (token: string) =>
  request<{ conversations: ConversationInfo[] }>(token, "/conversations")
    .then((r) => r.conversations);

export const loadConversation = (token: string, id: string) =>
  request<{ turns: Turn[] }>(token, conversationPath(id)).then((r) => r.turns);

export const saveConversation = (token: string, id: string, turns: Turn[]) =>
  request<unknown>(token, conversationPath(id), {
    title: turns[0].question.replace(/\s+/g, " ").slice(0, 120),
    turns: turns.map((t) => ({ ...t, result: t.result && slim(t.result) })),
  }, "PUT");

export const deleteConversation = (token: string, id: string) =>
  request<unknown>(token, conversationPath(id), undefined, "DELETE");

export const loadWorkspace = (token: string) => request<Workspace>(token, "/workspace");

export const saveWorkspace = (token: string, data: Workspace) =>
  request<unknown>(token, "/workspace", data, "PUT");

/** One agent run over the WebSocket. `cancel` stops waiting; the promise then rejects. */
export function ask(
  token: string,
  question: string,
  history: HistoryTurn[],
  onEvent: (ev: NodeEvent) => void,
): { result: Promise<RunResult>; cancel: () => void } {
  let ws: WebSocket | undefined;
  let cancelled = false;
  const result = new Promise<RunResult>((resolve, reject) => {
    ws = runAgentWS(
      "renovation", question, token,
      ({ kind, data }) => {
        if (kind === "event") onEvent(data as NodeEvent);
        else if (kind === "result") resolve(data as RunResult);
        else if (kind === "error") reject(new Error(`משהו השתבש בזמן החיפוש: ${String(data)}`));
      },
      // after a result these are no-ops: a promise settles once
      () => reject(new Error(cancelled ? "החיפוש נעצר." : NO_SERVER)),
      () => reject(new Error(NO_SERVER)),
      history,
    );
  });
  return { result, cancel: () => { cancelled = true; ws?.close(); } };
}
