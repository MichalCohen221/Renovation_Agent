// Pure helpers for the renovation screen: step labels, formatting, files in and out.

import type { NodeUsage, Offer, RunResult, UsageByNode } from "./apiRenovation";
import type { NodeEvent } from "./types";

export const STEP_LABELS: Record<string, string> = {
  guard_input: "בדיקת הבקשה",
  classify: "הבנת הבקשה",
  search_prices: "חיפוש מחירים ברשת",
  check_pages: "בדיקת המחיר וההובלה בדפי החנויות",
  extract_prices: "איסוף המחירים מהתוצאות",
  evaluate_prices: "אימות כל מחיר מול המקור",
  compose_prices: "הכנת ההשוואה",
  retrieve_knowledge: "חיפוש במאגר הידע",
  web_fallback: "חיפוש מידע ברשת",
  answer_knowledge: "כתיבת התשובה",
  learn_knowledge: "שמירת ידע חדש במאגר",
  excluded_notice: "הכנת המלצה",
  refuse: "הכנת תשובה",
};

export interface Step { label: string; done: boolean; ok: boolean; ms?: number }

/** node_start / node_end events -> one row per step. */
export function toSteps(trace: (NodeEvent & { ok?: boolean })[]): Step[] {
  const steps: (Step & { node: string })[] = [];
  for (const ev of trace) {
    if (ev.type === "node_start") {
      steps.push({ node: ev.node, label: STEP_LABELS[ev.node] ?? ev.node, done: false, ok: true });
    } else if (ev.type === "node_end") {
      const open = steps.findLast((s) => s.node === ev.node && !s.done);
      if (open) { open.done = true; open.ok = ev.ok !== false; open.ms = ev.duration_ms; }
    }
  }
  return steps;
}

export const formatPrice = (n: number) =>
  `₪${n.toLocaleString("he-IL", { maximumFractionDigits: 2 })}`;

export const formatDelivery = (n: number | null) =>
  n == null ? "לא ידוע" : n === 0 ? "חינם" : formatPrice(n);

export const formatUsd = (n: number) => `$${n.toFixed(n > 0 && n < 0.001 ? 5 : 3)}`;

export const formatSeconds = (ms: number) => `${(ms / 1000).toFixed(1)} שנ׳`;

export function formatDate(iso: string): string {
  const [y, m, d] = iso.split("-");
  return d ? `${d}/${m}/${y}` : iso;
}

/** Only web links are clickable: offer and source URLs come from search results. */
export const isWebUrl = (url: string) => /^https?:\/\//i.test(url);

export function siteName(url: string): string {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}

export function addUsage(total: UsageByNode, next: UsageByNode): UsageByNode {
  const out = { ...total };
  for (const [node, u] of Object.entries(next)) {
    const prev: NodeUsage = out[node]
      ?? { model: u.model, input_tokens: 0, output_tokens: 0, cost_usd: 0 };
    out[node] = {
      model: u.model,
      input_tokens: prev.input_tokens + u.input_tokens,
      output_tokens: prev.output_tokens + u.output_tokens,
      cost_usd: prev.cost_usd == null || u.cost_usd == null ? null : prev.cost_usd + u.cost_usd,
    };
  }
  return out;
}

/** The price answer is "intro, markdown table, tip". The table is drawn as a component. */
export function splitPriceAnswer(text: string): { before: string; after: string } {
  const lines = text.split("\n");
  const first = lines.findIndex((l) => l.startsWith("|"));
  if (first === -1) return { before: text, after: "" };
  const last = lines.findLastIndex((l) => l.startsWith("|"));
  return { before: lines.slice(0, first).join("\n"), after: lines.slice(last + 1).join("\n") };
}

/** What the agent needs to remember of an answer: offers without their long links. */
export function answerForHistory(r: RunResult): string {
  const text = r.final_answer ?? "";
  if (!r.offers?.length) return text;
  const offers = r.offers.map((o) => 
    `- ${o.title}, ${o.store}, ${formatPrice(o.price)}, הובלה: ${formatDelivery(o.delivery)}`);
  return [splitPriceAnswer(text).before.trim(), ...offers].join("\n");
}

// ── shopping list ─────────────────────────────────────────────────────────────

export const MAX_LIST_ITEMS = 15;

export function parseList(text: string): string[] {
  const items = text.split(/\r?\n/)
    .map((l) => l.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").trim())
    .filter((l) => l && !l.startsWith("#"));
  return [...new Set(items)];
}

/** Hebrew text files from older Windows programs are not UTF-8. */
export async function readTextFile(file: File): Promise<string> {
  const bytes = await file.arrayBuffer();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1255").decode(bytes);
  }
}

// ── downloads ─────────────────────────────────────────────────────────────────

function download(name: string, text: string, type: string) {
  // BOM: Excel and Notepad then read the Hebrew correctly
  const url = URL.createObjectURL(new Blob(["﻿" + text], { type: `${type};charset=utf-8` }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function stamp(): string {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
}

function csvCell(value: string | number): string {
  let s = String(value);
  // titles come from web pages: never let Excel treat one as a formula
  if (typeof value === "string" && /^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return `"${s.replace(/"/g, '""')}"`;
}

export function downloadOffers(rows: (Offer & { product: string })[]) {
  const lines = [["מוצר מבוקש", "שם המוצר", "מידה בס״מ", "חנות", "מחיר בש״ח",
    "הובלה בש״ח", "סה״כ בש״ח", "בדיקת מחיר", "קישור"],
    ...rows.map((o) => [o.product, o.title,
      o.size + (o.size_match === "different" ? " (לא המידה שביקשת)" : ""), o.store, o.price,
      o.delivery ?? "לא ידוע", o.total ?? "לא ידוע",
      o.checked ? "נבדק בדף החנות" : "מתוצאת חיפוש, לא נבדק", o.url])];
  download(`prices-${stamp()}.csv`, lines.map((r) => r.map(csvCell).join(",")).join("\r\n"), "text/csv");
}

export function downloadConversation(
  turns: { question: string; answer: string }[], summary: string,
) {
  const out = [`תקציר שיחה עם עוזר השיפוץ · ${new Date().toLocaleString("he-IL")}`, ""];
  if (summary) out.push("תקציר:", summary, "");
  out.push("השיחה המלאה:");
  for (const t of turns) out.push("", `שאלה: ${t.question}`, `תשובה: ${t.answer}`, "-".repeat(40));
  download(`summary-${stamp()}.txt`, out.join("\r\n"), "text/plain");
}
