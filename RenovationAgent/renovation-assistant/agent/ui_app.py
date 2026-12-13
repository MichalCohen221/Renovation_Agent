"""Hebrew (RTL) web UI for the renovation agent, built with Streamlit.

Every feature of the agent is reachable from here (one tab per feature):
    צ'אט            questions + price requests, live step display, sources, per-request cost
    חיפוש מחירים    pick a product from the list or type one, price table, CSV download
    רשימת קניות      upload / paste a shopping list, prices for every line, one CSV
    מאגר הידע        knowledge-base status, search, refresh with approve / decline
    עלות ושימוש      tokens and cost per step and in total
    תקציר שיחה       conversation summary as a text file
    עזרה            what the assistant can and cannot do

Do not run this file directly; start it with the launcher:
    python -m agent.ui            # real model if an OpenRouter key is set
    python -m agent.ui --mock     # demo mode: no key, no network
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import os
import sys
import traceback
import uuid
from pathlib import Path

# Streamlit runs this file as a script, so make sure the project root is importable.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env", override=False)
load_dotenv(override=False)

from langgraph.types import Command  # noqa: E402

from core.agents.renovation import costs, knowledge  # noqa: E402
from core.agents.renovation import graph as reno_graph  # noqa: E402
from core.providers.openrouter import OpenRouterProvider  # noqa: E402
from core.runtime.orchestrator import run_agent  # noqa: E402
from core.security.api_keys import resolve_openrouter_key  # noqa: E402

NODE_LABELS = {
    "guard_input": "בדיקת בטיחות",
    "classify": "הבנת הבקשה",
    "retrieve_knowledge": "חיפוש במאגר הידע",
    "web_fallback": "חיפוש מידע ברשת",
    "answer_knowledge": "ניסוח תשובה",
    "search_prices": "חיפוש מחירים ברשת",
    "extract_prices": "שליפת מחירים מהתוצאות",
    "evaluate_prices": "אימות המחירים",
    "compose_prices": "בניית טבלת מחירים",
    "excluded_notice": "ריצוף וחיפוי",
    "refuse": "מחוץ לתחום",
}
ROUTE_LABELS = {"price": "חיפוש מחירים", "knowledge": "שאלת ידע", "excluded": "ריצוף/חיפוי",
                "out_of_scope": "מחוץ לתחום"}

EXCLUDED_NOTE = ("ריצוף וחיפוי קירות אינם נכללים. המחירים ברשת בקטגוריות האלה לרוב אינם "
                 "אמינים, ולכן עדיף לבקר בחנות פיזית. בקטגוריות אלה לא מוצגים מחירים.")
MAX_LIST_ITEMS = 15

RTL_CSS = """
<style>
  html, body, [data-testid="stAppViewContainer"], [data-testid="stSidebar"],
  [data-testid="stChatMessage"], .stMarkdown, .stTextInput, .stSelectbox, textarea, input,
  [data-testid="stExpander"], [data-testid="stStatusWidget"], [data-testid="stMetric"] {
      direction: rtl; text-align: right;
  }
  [data-baseweb="tab-list"] { direction: rtl; }
  [data-testid="stChatMessage"] { flex-direction: row-reverse; }
  [data-testid="stChatMessageContent"] { text-align: right; }
  [data-testid="stDataFrame"], [data-testid="stTable"] { direction: rtl; }
  .stMarkdown ul, .stMarkdown ol { padding-right: 1.2em; padding-left: 0; }
  code, pre { direction: ltr; text-align: left; }
</style>
"""

HELP_MD = """
### מה עוזר השיפוץ יודע לעשות
- **לענות על שאלות שיפוץ**: חומרים, התאמה, התקנה, תחזוקה ומגמות עיצוב. התשובה מבוססת על
  מאגר הידע של העוזר, ואם אין בו תשובה טובה, על חיפוש ברשת. המקורות מוצגים מתחת לתשובה.
- **לחפש ולהשוות מחירים** של מוצרי שיפוץ בישראל: אמבטיות, ברזים וסוללות סמויות, אביזרי
  מקלחת, כרכובים, לוחות גבס, דשא סינטטי, כיורים, ארונות אמבטיה, מזגנים ועוד. אפשר לבחור
  מוצר מהרשימה או לכתוב כל מוצר אחר. מוצג רק מחיר שמופיע במפורש במקור, ותמיד עם קישור.
- **רשימת קניות**: מעלים קובץ טקסט (או מדביקים רשימה), מוצר בכל שורה, ומקבלים מחירים לכולם
  בטבלה אחת.
- **שמירה**: טבלאות המחירים נשמרות לקובץ Excel (CSV), והשיחה נשמרת כתקציר בקובץ טקסט.
- **עדכון מאגר הידע**: נושאים שמשתנים (כמו מגמות עיצוב) מתעדכנים מהרשת אחת לכ-4 חודשים,
  ורק אחרי שמאשרים.
- **עלות ושימוש**: כמה טוקנים נוצלו ומה העלות, לכל שלב ובסך הכול.

### מה לא נכלל
**ריצוף וחיפוי קירות** (אריחים, פרקט, קרמיקה, פורצלן): המחירים ברשת בקטגוריות האלה לרוב
אינם אמינים, ולכן העוזר ממליץ לבקר בחנות פיזית ולא מציג מחירים. נושאים שאינם קשורים לשיפוץ
הבית לא נענים.

### דוגמאות לשאלות
- כמה עולה סוללה סמויה למקלחת?
- איזה גבס מתאים לחדר רחצה?
- מה ההבדל בין אמבטיה אקרילית לאמבטיית פלדה?
- מה בטרנד בארונות אמבטיה?

### טיפים
- בחיפוש מחירים, ככל שהתיאור מדויק יותר (מידה, סוג, צבע, דגם) התוצאות טובות יותר.
- המחירים נלקחים מתוצאות חיפוש ועשויים להשתנות. כדאי לוודא באתר החנות לפני רכישה.
- במצב הדגמה (בלי מפתח OpenRouter) התשובות והמחירים אינם אמיתיים.
"""


# --- setup ------------------------------------------------------------------------------
st.set_page_config(page_title="עוזר שיפוץ", page_icon="🛠️", layout="wide")
st.markdown(RTL_CSS, unsafe_allow_html=True)

forced_mock = os.environ.get("RENOVATION_MOCK") == "1"
has_key = bool(resolve_openrouter_key())


@st.cache_resource(show_spinner=False)
def get_agent(mock: bool):
    return reno_graph.make_agent(mock=True if mock else None)


ss = st.session_state
ss.setdefault("chat", [])          # [{role, content, offers?, route?, steps?, usage?, sources?}]
ss.setdefault("history", [])       # role/content window passed to the agent
ss.setdefault("transcript", [])    # [(question, answer)] for the summary
ss.setdefault("usage_total", {})   # node -> {model, input_tokens, output_tokens}
ss.setdefault("requests", 0)
ss.setdefault("last_usage", {})
ss.setdefault("pending", None)
ss.setdefault("price_result", None)
ss.setdefault("list_result", None)
ss.setdefault("refresh", None)     # {graph, config, payload, drafts} while waiting for approval
ss.setdefault("refresh_msg", None)


# --- helpers ----------------------------------------------------------------------------
def offers_table(offers: list[dict], with_product: bool = False) -> list[dict]:
    rows = []
    for o in offers:
        row = {"מוצר": o.get("title", ""), "חנות": o.get("store", ""),
               "מחיר (₪)": o.get("price"), "קישור": o.get("url", "")}
        if with_product:
            row = {"פריט ברשימה": o.get("product", ""), **row}
        rows.append(row)
    return rows


def offers_csv(offers: list[dict], product: str) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["product", "title", "store", "price", "url"])
    w.writeheader()
    for o in offers:
        w.writerow({"product": o.get("product", product), "title": o.get("title", ""),
                    "store": o.get("store", ""), "price": o.get("price", ""),
                    "url": o.get("url", "")})
    return buf.getvalue().encode("utf-8-sig")          # BOM so Excel shows Hebrew


def show_offers(offers: list[dict], product: str, key: str, with_product: bool = False) -> None:
    st.dataframe(offers_table(offers, with_product), hide_index=True, width="stretch",
                 column_config={"קישור": st.column_config.LinkColumn("קישור", display_text="פתח"),
                                "מחיר (₪)": st.column_config.NumberColumn(format="₪%d")})
    st.download_button("💾 שמירת המחירים לקובץ Excel (CSV)", offers_csv(offers, product),
                       file_name=f"prices-{dt.datetime.now():%Y%m%d-%H%M}.csv",
                       mime="text/csv", key=f"dl-{key}")


def fmt_usd(x: float) -> str:
    return f"${x:.6f}" if x < 0.01 else f"${x:.4f}"


def cost_rows(report: dict) -> list[dict]:
    return [{"שלב": NODE_LABELS.get(r["node"], r["node"]), "מודל": r["model"],
             "טוקנים נכנסים": r["input_tokens"], "טוקנים יוצאים": r["output_tokens"],
             "עלות בפועל": fmt_usd(r["cost_usd"]),
             "עלות תאורטית": fmt_usd(r["theoretical_cost_usd"])} for r in report["nodes"]]


def show_run_details(msg: dict) -> None:
    """Steps the agent went through, sources and the cost of this one request."""
    steps, usage, sources = msg.get("steps") or [], msg.get("usage") or {}, msg.get("sources")
    if not steps and not sources:
        return
    with st.expander("פרטי הריצה: שלבים, מקורות ועלות"):
        if msg.get("route"):
            st.caption(f"סוג הבקשה: {ROUTE_LABELS.get(msg['route'], msg['route'])}")
        for s in steps:
            icon = "✅" if s["ok"] else "❌"
            line = f"{icon} {NODE_LABELS.get(s['node'], s['node'])} · {s['ms']} מ\"ש"
            if s.get("error"):
                line += f" · {s['error']}"
            st.markdown(line)
        if sources:
            st.markdown("**מקורות:**")
            st.markdown("\n".join(f"- {src}" for src in sources[:10]))
        rep = costs.cost_report(usage)
        if rep["nodes"]:
            st.markdown("**עלות הבקשה:**")
            st.dataframe(cost_rows(rep), hide_index=True, width="stretch")
            st.caption(f"סה\"כ: {rep['input_tokens']} נכנסים, {rep['output_tokens']} יוצאים · "
                       f"בפועל {fmt_usd(rep['total_actual'])} · "
                       f"תאורטית {fmt_usd(rep['total_theoretical'])}")
        else:
            st.caption("בבקשה הזו לא היו קריאות למודל.")


def run_turn(text: str, mock: bool, *, remember: bool = True) -> dict | None:
    """One agent run with a live step display. Updates usage, history and transcript.
    Returns the final state plus a 'steps' list, or None on an error (shown on screen)."""
    steps: list[dict] = []
    with st.status("עובד על זה...", expanded=True) as status:
        def on_event(ev: dict) -> None:
            label = NODE_LABELS.get(ev.get("node", ""), ev.get("node", ""))
            if ev.get("type") == "node_start":
                status.update(label=f"{label}...")
            elif ev.get("type") == "node_end":
                steps.append({"node": ev["node"], "ms": ev.get("ms", 0), "ok": ev.get("ok", True),
                              "error": ev.get("error")})
                st.markdown(f"{'✅' if ev.get('ok') else '❌'} {label}")
        try:
            final = run_agent(get_agent(mock), text, history=ss.history, on_event=on_event)
        except Exception as exc:  # never show a raw traceback to the user
            status.update(label="אירעה שגיאה", state="error", expanded=True)
            st.error(f"אירעה שגיאה: {exc}. אפשר לנסות שוב.")
            if os.environ.get("RENOVATION_DEBUG"):
                st.code(traceback.format_exc())
            return None
        failed = bool(final.get("error"))
        status.update(label="הסתיים עם שגיאה" if failed else "הסתיים",
                      state="error" if failed else "complete", expanded=False)

    final["steps"] = steps
    answer = final.get("final_answer") or "(לא התקבלה תשובה)"
    if final.get("blocked") and final.get("block_reason"):
        answer += f"\n\n_הבקשה נחסמה: {final['block_reason']}_"
    final["final_answer"] = answer

    usage = final.get("usage_by_node") or {}
    ss.last_usage = usage
    ss.requests += 1
    for node, u in usage.items():
        acc = ss.usage_total.setdefault(node, {"model": u["model"], "input_tokens": 0,
                                               "output_tokens": 0})
        acc["input_tokens"] += u["input_tokens"]
        acc["output_tokens"] += u["output_tokens"]
    ss.transcript.append((text, answer))
    if remember and not final.get("blocked"):
        ss.history = (ss.history + [{"role": "user", "content": text},
                                    {"role": "assistant", "content": answer}])[-12:]
    return final


def render_message(i: int, msg: dict) -> None:
    with st.chat_message(msg["role"], avatar="🙂" if msg["role"] == "user" else "🛠️"):
        if msg.get("route") == "excluded":
            st.warning(EXCLUDED_NOTE)
        if msg.get("error"):
            st.error(msg["error"])
        st.markdown(msg["content"])
        offers = msg.get("offers") or []
        if offers:
            show_offers(offers, msg.get("product", ""), key=f"chat-{i}")
        if msg["role"] == "assistant":
            show_run_details(msg)


def ask_in_chat(text: str, mock: bool) -> None:
    ss.chat.append({"role": "user", "content": text})
    render_message(len(ss.chat) - 1, ss.chat[-1])
    with st.chat_message("assistant", avatar="🛠️"):
        final = run_turn(text, mock)
    if final is None:
        ss.chat.append({"role": "assistant", "content": "⚠️ אירעה שגיאה. אפשר לנסות שוב."})
        return
    msg = {"role": "assistant", "content": final["final_answer"], "route": final.get("route"),
           "steps": final["steps"], "usage": final.get("usage_by_node") or {},
           "sources": final.get("sources") if final.get("route") == "knowledge" else None,
           "error": final.get("error")}
    if final.get("route") == "price":
        msg["offers"] = final.get("offers") or []
        msg["product"] = final.get("product_query", text)
    ss.chat.append(msg)


def parse_list(raw: str) -> list[str]:
    lines = [ln.strip(" \t-•*") for ln in (raw or "").splitlines()]
    return [ln for ln in lines if ln and not ln.startswith("#")]


def kb_docs() -> list[dict]:
    rows, today = [], dt.date.today()
    for path in sorted(knowledge.CORPUS_DIR.glob("*.md")):
        meta, _ = knowledge.parse_doc(path.read_text(encoding="utf-8"))
        updated = knowledge._as_date(meta.get("updated"))
        age = (today - updated).days if updated else None
        volatile = meta.get("volatility") == "volatile"
        stale = volatile and (age is None or age >= knowledge.REFRESH_DAYS)
        rows.append({"נושא": meta.get("title", path.stem),
                     "סוג": "מתעדכן (מגמות/דגמים)" if volatile else "קבוע (ידע מקצועי)",
                     "עודכן": updated.strftime("%d/%m/%Y") if updated else "לא ידוע",
                     "לפני (ימים)": age, "מצב": "צריך עדכון" if stale else "מעודכן"})
    return rows


def llm_summary(mock: bool) -> str:
    cfg = reno_graph._CFG
    provider = OpenRouterProvider(model=cfg["model"], max_output_tokens=400,
                                  mock=True if mock else None)
    convo = "\n".join(f"שאלה: {q}\nתשובה: {a}" for q, a in ss.transcript)[-6000:]
    try:
        return provider.complete([
            {"role": "system", "content": "סכם בעברית, ב-5 נקודות לכל היותר, את השיחה עם "
                                          "עוזר השיפוץ: מה נשאל, אילו מוצרים ומחירים נמצאו, "
                                          "ומה הצעדים הבאים."},
            {"role": "user", "content": convo}]).text
    except Exception as exc:
        return f"(לא הצלחתי ליצור תקציר אוטומטי: {exc})"


def summary_text(body: str) -> str:
    lines = [f"תקציר שיחה עם עוזר השיפוץ · {dt.datetime.now():%d/%m/%Y %H:%M}", ""]
    if body:
        lines += ["תקציר:", body, ""]
    lines.append("השיחה:")
    for q, a in ss.transcript:
        lines += [f"שאלה: {q}", f"תשובה: {a}", "-" * 40]
    return "\n".join(lines)


# --- sidebar ----------------------------------------------------------------------------
with st.sidebar:
    st.header("🛠️ עוזר שיפוץ")
    if forced_mock:
        mock = True
        st.caption("מצב הדגמה פעיל (הופעל עם ‎--mock‎). התשובות והמחירים אינם אמיתיים.")
    elif not has_key:
        mock = True
        st.caption("לא נמצא מפתח OpenRouter, ולכן הממשק פועל במצב הדגמה. "
                   "כדי לקבל תוצאות אמיתיות, מלאו את המפתח בקובץ ‎.env‎ והפעילו מחדש.")
    else:
        mock = st.toggle("מצב הדגמה (בלי רשת)", value=False)

    stale = knowledge.stale_docs(knowledge.CORPUS_DIR, knowledge.REFRESH_DAYS)
    if stale:
        st.warning(f"יש {len(stale)} נושאים במאגר הידע שלא עודכנו יותר מ-4 חודשים. "
                   "אפשר לעדכן אותם בלשונית 'מאגר הידע'.", icon="📚")

    side_stats = st.empty()        # filled at the end of the run, so it is never stale
    if st.button("🧹 שיחה חדשה", width="stretch"):
        for k in ("chat", "history", "transcript"):
            ss[k] = []
        ss.usage_total, ss.last_usage, ss.requests = {}, {}, 0
        ss.price_result = ss.list_result = None
        st.rerun()

    st.divider()
    st.info(EXCLUDED_NOTE, icon="ℹ️")


# --- main -------------------------------------------------------------------------------
st.title("🛠️ עוזר שיפוץ")
st.caption("חיפוש מוצרים, השוואת מחירים וייעוץ לשיפוץ הבית.")

(tab_chat, tab_price, tab_list, tab_kb, tab_cost, tab_summary, tab_help) = st.tabs(
    ["💬 צ'אט", "🔎 חיפוש מחירים", "📝 רשימת קניות", "📚 מאגר הידע", "💰 עלות ושימוש",
     "📄 תקציר שיחה", "❓ עזרה"])

# --- tab: chat ----------------------------------------------------------------------------
with tab_chat:
    if not ss.chat:
        st.markdown("כתבו שאלה בתיבה למטה. **דוגמאות:**")
        examples = ["כמה עולה סוללה סמויה למקלחת?", "איזה גבס מתאים לחדר רחצה?",
                    "מה ההבדל בין אמבטיה אקרילית לאמבטיית פלדה?"]
        cols = st.columns(len(examples))
        for col, ex in zip(cols, examples):
            if col.button(ex, width="stretch"):
                ss.pending = ex

    for i, m in enumerate(ss.chat):
        render_message(i, m)

    typed = st.chat_input("כתבו כאן שאלה או מוצר לחיפוש...")
    text = typed or ss.pending
    ss.pending = None
    if text:
        ask_in_chat(text.strip(), mock)
        st.rerun()

# --- tab: price search ------------------------------------------------------------------
with tab_price:
    st.subheader("חיפוש והשוואת מחירים")
    st.caption("בחרו מוצר מהרשימה, או כתבו כל מוצר אחר. המחירים ממוינים מהזול ליקר.")
    cats = reno_graph.CATEGORIES
    names = [c["name"] for c in cats]
    mode = st.radio("איך לחפש?", ["מוצר מהרשימה", "מוצר אחר (טקסט חופשי)"], horizontal=True)
    if mode == "מוצר מהרשימה":
        choice = st.selectbox("מוצר", names, index=None, placeholder="בחרו מוצר...")
        extra = st.text_input("פרטים נוספים (לא חובה)", placeholder="למשל: 170 ס\"מ, לבן, אקרילי")
        query = f"{cats[names.index(choice)]['query']} {extra}".strip() if choice else ""
    else:
        query = st.text_input("איזה מוצר לחפש?", placeholder="למשל: אסלה תלויה עם מיכל סמוי")
    if st.button("🔎 חפש מחירים", type="primary", disabled=not query.strip(), key="price-go"):
        final = run_turn(f"כמה עולה {query.strip()}", mock)
        ss.price_result = final and {
            "query": query.strip(), "route": final.get("route"),
            "answer": final["final_answer"], "offers": final.get("offers") or [],
            "product": final.get("product_query", query), "error": final.get("error"),
            "steps": final["steps"], "usage": final.get("usage_by_node") or {}}
    res = ss.price_result
    if res:
        st.divider()
        if res["route"] == "excluded":
            st.warning(EXCLUDED_NOTE)
            st.markdown(res["answer"])
        elif res["route"] != "price":
            if res.get("error"):
                st.error(res["error"])
            st.markdown(res["answer"])
        elif res["offers"]:
            cheapest = res["offers"][0]
            c1, c2, c3 = st.columns(3)
            c1.metric("הצעות שנמצאו", len(res["offers"]))
            c2.metric("המחיר הזול ביותר", f"₪{cheapest['price']:,.0f}")
            c3.metric("בחנות", cheapest["store"])
            show_offers(res["offers"], res["product"], key="price-tab")
            with st.expander("התשובה המלאה של העוזר"):
                st.markdown(res["answer"])
        else:
            if res.get("error"):
                st.error(res["error"])
            st.info(res["answer"])
        show_run_details({"steps": res["steps"], "usage": res["usage"], "route": res["route"]})

# --- tab: shopping list -----------------------------------------------------------------
with tab_list:
    st.subheader("רשימת קניות")
    st.caption(f"מוצר אחד בכל שורה (עד {MAX_LIST_ITEMS} מוצרים). שורות שמתחילות ב-# לא נחשבות. "
               "אפשר להעלות קובץ טקסט או להדביק את הרשימה.")
    up = st.file_uploader("העלאת קובץ טקסט (txt)", type=["txt"])
    raw = ""
    if up is not None:
        try:
            raw = up.getvalue().decode("utf-8-sig")
        except UnicodeDecodeError:
            st.error("לא הצלחתי לקרוא את הקובץ. שמרו אותו כטקסט בקידוד UTF-8 ונסו שוב.")
    pasted = st.text_area("או הדביקו כאן את הרשימה", value=raw, height=150,
                          placeholder="אמבטיה 170\nסוללה סמויה\nכיור לאמבטיה")
    items = parse_list(pasted)
    if len(items) > MAX_LIST_ITEMS:
        st.warning(f"ברשימה {len(items)} מוצרים. יחופשו רק {MAX_LIST_ITEMS} הראשונים.")
        items = items[:MAX_LIST_ITEMS]
    if items:
        st.markdown(f"נמצאו **{len(items)}** מוצרים: " + ", ".join(items))
    if st.button("🔎 חפש מחירים לכל הרשימה", type="primary", disabled=not items, key="list-go"):
        collected, per_item = [], []
        bar = st.progress(0.0, text="מתחיל...")
        for n, item in enumerate(items, start=1):
            bar.progress((n - 1) / len(items), text=f"מחפש ({n}/{len(items)}): {item}")
            st.markdown(f"**{item}**")
            final = run_turn(f"כמה עולה {item}", mock, remember=False)
            offers = (final or {}).get("offers") or []
            if final and final.get("route") == "excluded":
                note = "ריצוף/חיפוי: מומלץ חנות פיזית, בלי מחיר"
            elif final is None or final.get("error"):
                note = "שגיאה בחיפוש"
            elif not offers:
                note = "לא נמצאו מחירים אמינים"
            else:
                note = f"{len(offers)} הצעות"
            for o in offers:
                collected.append({**o, "product": item})
            per_item.append({"פריט": item, "תוצאה": note,
                             "הזול ביותר (₪)": offers[0]["price"] if offers else None,
                             "חנות": offers[0]["store"] if offers else ""})
        bar.progress(1.0, text="הסתיים")
        ss.list_result = {"collected": collected, "per_item": per_item}
    res = ss.list_result
    if res:
        st.divider()
        st.markdown("**סיכום לפי פריט:**")
        st.dataframe(res["per_item"], hide_index=True, width="stretch",
                     column_config={"הזול ביותר (₪)": st.column_config.NumberColumn(format="₪%d")})
        total = sum(r["הזול ביותר (₪)"] or 0 for r in res["per_item"])
        if total:
            st.metric("סך הכול לפי המחיר הזול ביותר לכל פריט", f"₪{total:,.0f}")
        if res["collected"]:
            st.markdown(f"**כל ההצעות ({len(res['collected'])}):**")
            show_offers(res["collected"], "shopping-list", key="list-tab", with_product=True)
        else:
            st.info("לא נמצאו הצעות מחיר לאף פריט ברשימה.")

# --- tab: knowledge base ------------------------------------------------------------------
with tab_kb:
    st.subheader("מאגר הידע")
    st.caption("העוזר עונה קודם מתוך המאגר הזה, ורק אם אין בו תשובה טובה הוא מחפש ברשת. "
               "נושאים קבועים לא משתנים. נושאים מתעדכנים (כמו מגמות עיצוב) צריכים עדכון "
               f"אחת ל-{knowledge.REFRESH_DAYS} ימים בערך.")
    st.dataframe(kb_docs(), hide_index=True, width="stretch")

    with st.expander("🔍 חיפוש במאגר הידע (מה העוזר ימצא לשאלה)"):
        q = st.text_input("שאלה", key="kb-q", placeholder="למשל: גבס לחדר רחטב")
        if q.strip():
            hits = knowledge.build_index().search(knowledge.expand_query(q), k=4)
            min_score = (reno_graph._CFG.get("rag") or {}).get("min_score", 2.0)
            if not hits:
                st.info("לא נמצא קטע מתאים. במקרה כזה העוזר מחפש ברשת.")
            for chunk, score in hits:
                good = "✅ מספיק טוב לתשובה" if score >= min_score else "⚪ חלש מדי, יחפש ברשת"
                st.markdown(f"**{chunk.doc}** · ציון {score:.1f} · {good}")
                st.caption(chunk.text[:400] + ("…" if len(chunk.text) > 400 else ""))

    st.markdown("#### עדכון המאגר")
    if ss.refresh_msg:
        kind, text = ss.refresh_msg
        getattr(st, kind)(text)
    pend = ss.refresh
    if pend is None:
        force = st.checkbox("לעדכן את כל הנושאים המתעדכנים גם אם עוד לא עברו 4 חודשים",
                            value=not stale)
        if st.button("🔄 בדיקה והכנת עדכון", key="kb-check"):
            ss.refresh_msg = None
            graph = knowledge.build_refresh_graph(mock=True if mock else None)
            config = {"configurable": {"thread_id": str(uuid.uuid4())}}
            try:
                with st.spinner("מחפש מידע עדכני ומכין טיוטות..."):
                    result = graph.invoke({"force": force}, config=config)
            except Exception as exc:
                ss.refresh_msg = ("error", f"העדכון נכשל: {exc}")
            else:
                if result.get("__interrupt__"):
                    ss.refresh = {"graph": graph, "config": config,
                                  "payload": result["__interrupt__"][0].value,
                                  "drafts": graph.get_state(config).values.get("drafts", []),
                                  "skipped": result.get("skipped", [])}
                elif not result.get("docs"):
                    ss.refresh_msg = ("success", "מאגר הידע מעודכן. אין נושאים שדורשים עדכון.")
                else:
                    reasons = "\n".join(f"- {s}" for s in result.get("skipped", []))
                    ss.refresh_msg = ("info", "לא הוכן עדכון לאף נושא.\n\n" + reasons)
            st.rerun()
    else:
        st.info(pend["payload"].get("question", "לעדכן?"))
        for d in pend["drafts"]:
            with st.expander(f"טיוטה: {d['title']}"):
                st.markdown(knowledge.parse_doc(d["content"])[1])
                if d.get("sources"):
                    st.caption("מקורות: " + " · ".join(d["sources"][:5]))
        for s in pend.get("skipped", []):
            st.caption(f"דילוג: {s}")
        c1, c2 = st.columns(2)
        approve = c1.button("✅ כן, לעדכן", type="primary", width="stretch", key="kb-yes")
        decline = c2.button("❌ לא, לבטל", width="stretch", key="kb-no")
        if approve or decline:
            result = pend["graph"].invoke(Command(resume=bool(approve)), config=pend["config"])
            written = result.get("written") or []
            if written:
                reno_graph.reload_index()
                ss.refresh_msg = ("success", "עודכנו: " + ", ".join(written))
            else:
                ss.refresh_msg = ("info", "העדכון בוטל. לא נכתב אף קובץ.")
            ss.refresh = None
            st.rerun()

# --- tab: cost ----------------------------------------------------------------------------
with tab_cost:
    st.subheader("עלות ושימוש")
    rep = costs.cost_report(ss.usage_total)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("בקשות", ss.requests)
    c2.metric("טוקנים נכנסים", f"{rep['input_tokens']:,}")
    c3.metric("טוקנים יוצאים", f"{rep['output_tokens']:,}")
    c4.metric("עלות בפועל", fmt_usd(rep["total_actual"]))
    if rep["nodes"]:
        st.markdown("**מצטבר בשיחה, לפי שלב:**")
        st.dataframe(cost_rows(rep), hide_index=True, width="stretch")
        st.caption(f"עלות תאורטית מצטברת: {fmt_usd(rep['total_theoretical'])}. במודלים חינמיים "
                   "העלות בפועל היא 0, והעלות התאורטית מראה כמה זה היה עולה במודל בתשלום דומה.")
        last = costs.cost_report(ss.last_usage)
        if last["nodes"]:
            st.markdown("**הבקשה האחרונה:**")
            st.dataframe(cost_rows(last), hide_index=True, width="stretch")
    else:
        st.info("עדיין לא היו קריאות למודל בשיחה הזו.")
    if mock:
        st.caption("במצב הדגמה מספרי הטוקנים הם הערכה בלבד.")

# --- tab: summary -------------------------------------------------------------------------
with tab_summary:
    st.subheader("תקציר שיחה")
    if not ss.transcript:
        st.info("אין עדיין שיחה לסכם. שאלו משהו בצ'אט או חפשו מחירים.")
    else:
        st.caption(f"בשיחה {len(ss.transcript)} שאלות. התקציר נשמר כקובץ טקסט.")
        with_ai = st.checkbox("להוסיף תקציר קצר שנכתב על ידי המודל", value=True)
        if st.button("📄 הכנת תקציר", type="primary", key="sum-go"):
            with st.spinner("מכין תקציר..."):
                ss.summary = summary_text(llm_summary(mock) if with_ai else "")
        if ss.get("summary"):
            st.text_area("התקציר", ss.summary, height=300)
            st.download_button("💾 שמירת התקציר לקובץ", ss.summary.encode("utf-8-sig"),
                               file_name=f"summary-{dt.datetime.now():%Y%m%d-%H%M}.txt",
                               mime="text/plain", key="dl-summary")

# --- tab: help ----------------------------------------------------------------------------
with tab_help:
    st.markdown(HELP_MD)

# --- sidebar stats (last, so they include whatever ran in this pass) --------------------
with side_stats.container():
    report = costs.cost_report(ss.usage_total)
    st.metric("בקשות בשיחה", ss.requests)
    if report["nodes"]:
        st.caption(f"שימוש מצטבר: {report['input_tokens']} טוקנים נכנסים, "
                   f"{report['output_tokens']} יוצאים · עלות {fmt_usd(report['total_actual'])}")
