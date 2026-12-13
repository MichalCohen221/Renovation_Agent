"""תהליך העבודה (Workflow) של סוכן השיפוץ, בנוי ב-LangGraph.

הקובץ הזה מגדיר רק את *המסלול*: אילו צמתים (nodes) יש ובאיזה סדר הם רצים.
הקוד של כל צומת נמצא ב-nodes.py.

    התחלה -> guard_input -> (קלט חסום? סוף : classify)
    classify -> שאלת ידע    -> retrieve_knowledge -> (נמצאה התאמה במאגר? answer_knowledge
                                                                       : web_fallback)
                               web_fallback -> answer_knowledge -> learn_knowledge -> סוף
                               (learn_knowledge שומר במאגר ידע קבוע שלא היה בו)
                               (אם answer_knowledge קובע שהקטע מהמאגר לא עונה על השאלה,
                                הוא שולח פעם אחת ל-web_fallback)
             -> מחיר        -> search_prices -> check_pages -> extract_prices -> evaluate_prices
                               evaluate_prices -> (אין הצעה במידה שביקשו ונשאר ניסיון?
                                                   search_prices : compose_prices) -> סוף
             -> ריצוף/חיפוי -> excluded_notice -> סוף
             -> מחוץ לתחום  -> refuse -> סוף

ההגדרות, ה-Skill, אינדקס מאגר הידע ומאשר הגישה לרשת נטענים פעם אחת, כשהתוכנה עולה.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from core.agents.renovation import knowledge, nodes
from core.runtime.events import Tracer
from core.runtime.orchestrator import traced
from core.runtime.state import AgentState
from core.security.permissions import PermissionBroker
from core.tools.skills import load_skills

# ------------------------------------------------------------------------------------------
# טעינה חד-פעמית (קורית פעם אחת כשהתוכנה עולה, ולא בכל שאלה)
# ------------------------------------------------------------------------------------------

_DIR = Path(__file__).parent                       # התיקייה של הסוכן
_CFG = yaml.safe_load((_DIR / "agent.yaml").read_text(encoding="utf-8"))   # קובץ ההגדרות
_SKILLS_TEXT = load_skills(_DIR, _CFG.get("skills", []))   # כללי העבודה מ-SKILL.md

# חלקים מתוך agent.yaml, כדי שלא נצטרך לחפש אותם כל פעם מחדש
_ROUTING = _CFG.get("routing", {}) or {}           # רשימות המילים לניתוב
_RAG = _CFG.get("rag", {}) or {}                   # הגדרות מאגר הידע
_WEB = _CFG.get("web", {}) or {}                   # הגדרות החיפוש ברשת

# אינדקס החיפוש של מאגר הידע (BM25) - נבנה מקבצי ה-md בתיקיית corpus
_INDEX = knowledge.build_index()

# "השומר" של הרשת: מאשר יציאה לאינטרנט רק לדומיינים שברשימה המותרת ב-agent.yaml
# מנוע החיפוש ברשת (openrouter או duckduckgo) וההגדרות שלו, מתוך agent.yaml
_BACKEND = _WEB.get("backend", "duckduckgo")
_SEARCH = {"backend": _BACKEND, "backend_cfg": _WEB.get(_BACKEND) or {}}

_PAGES = _WEB.get("product_pages", {}) or {}        # פתיחת דפי המוצר בחנויות

_BROKER = PermissionBroker(domain_allowlist=_WEB.get("domain_allowlist", []),
                           allow_network=True)

# רשימת המוצרים לתפריט ב-CLI (נקראת מ-agent.yaml)
CATEGORIES: list[dict] = _CFG.get("categories", []) or []


def reload_index() -> None:
    """בונה מחדש את אינדקס מאגר הידע. נקרא אחרי עדכון המאגר (פעם ב-4 חודשים),
    כדי שהסוכן ישתמש במידע החדש בלי להפעיל את התוכנה מחדש."""
    global _INDEX
    _INDEX = knowledge.build_index()


# ------------------------------------------------------------------------------------------
# פונקציות החלטה: אחרי צומת מסוים, הן קובעות לאיזה צומת ממשיכים
# ------------------------------------------------------------------------------------------

def _after_input(state: AgentState) -> str:
    """אחרי בדיקת הקלט: אם הקלט נחסם (ריק או ארוך מדי) - מסיימים. אחרת - לסיווג."""
    return "END" if state.get("blocked") else "classify"


def _after_classify(state: AgentState) -> str:
    """אחרי הסיווג: בוחרים מסלול לפי סוג הבקשה.
    מחיר -> חיפוש מחירים | ידע -> מאגר הידע | ריצוף/חיפוי -> הודעה קבועה | כל השאר -> סירוב."""
    return {"price": "search_prices", "knowledge": "retrieve_knowledge",
            "excluded": "excluded_notice"}.get(state.get("route", ""), "refuse")


def _after_retrieve(state: AgentState) -> str:
    """אחרי החיפוש במאגר: אם נמצא קטע מתאים - עונים ממנו. אם לא - מחפשים ברשת."""
    return "answer_knowledge" if state.get("kb_hit") else "web_fallback"


def _after_answer(state: AgentState) -> str:
    """לולאת משוב: אם מודל התשובה קבע שהקטע מהמאגר לא באמת עונה על השאלה,
    הוא מחזיר תשובה ריקה, ואז הולכים לחפש ברשת.
    אם התשובה הגיעה מהרשת - שומרים ממנה את הידע הקבוע במאגר. אחרת - מסיימים."""
    if not state.get("final_answer"):
        return "web_fallback"
    from_web = not state.get("kb_hit") and state.get("retrieved") and not state.get("error")
    return "learn_knowledge" if from_web and _RAG.get("learn_from_web", True) else "END"


def _after_evaluate(state: AgentState) -> str:
    """השער (Gate) של מסלול המחירים: אם אחרי הבדיקה לא נשאר אף מחיר תקין, או שכל
    ההצעות הן במידה אחרת מזו שביקשו, ועוד לא נוצלו כל הניסיונות (max_price_attempts) - מחפשים שוב עם שאילתה רחבה יותר.
    אחרת - בונים את התשובה (גם אם היא 'לא נמצאו מחירים')."""
    offers = state.get("offers") or []
    if all(o["size_match"] in ("different", "unknown") for o in offers) and not state.get("error") and \
            int(state.get("price_attempts", 0)) < int(_WEB.get("max_price_attempts", 2)):
        return "search_prices"
    return "compose_prices"


# ------------------------------------------------------------------------------------------
# הסוכן עצמו
# ------------------------------------------------------------------------------------------

class RenovationAgent:
    name = _CFG["name"]          # "renovation" - השם שבו הסוכן רשום במערכת
    config = _CFG

    def __init__(self, mock: bool | None = None, model: str | None = None):
        # mock=True: עבודה בלי מפתח ובלי רשת (תשובות לדוגמה), לבדיקות ולהדגמה
        self.mock = mock
        # model: אפשרות להחליף את המודל בכל השלבים. משמש את ה-eval של השוואת המודלים.
        # אם לא הועבר - לוקחים את המודלים מ-agent.yaml
        self.compare = model is not None
        self.model = model or _CFG["model"]
        self.classifier_model = model or _CFG.get("classifier_model", _CFG["model"])

    def build(self, tracer: Tracer):
        """בונה את הגרף. נקרא בכל ריצה. tracer אוסף את זמני הצמתים ומדפיס
        '[INFO] Entering Node: ...' בזמן אמת."""

        # הגדרות המודל שמשותפות לכל הצמתים שכותבים טקסט
        llm = dict(model=self.model, max_output_tokens=_CFG["max_output_tokens"],
                   budget_tokens=_CFG["budget_tokens"], mock=self.mock)

        # כל הצמתים בגרף. partial "מקבע" לכל צומת את ההגדרות שלו מראש,
        # כך שבזמן הריצה הצומת מקבל רק את ה-state (מצב השיחה).
        n = {
            # בדיקת קלט בסיסית (Guardrail): ריק? ארוך מדי?
            "guard_input": nodes.guard_input,

            # סיווג הבקשה לאחד מארבעת המסלולים
            "classify": partial(
                nodes.classify, model=self.classifier_model,
                budget_tokens=_CFG["budget_tokens"], mock=self.mock,
                excluded_kws=_ROUTING.get("excluded_keywords", []),
                price_kws=_ROUTING.get("price_keywords", []),
                reno_kws=_ROUTING.get("renovation_keywords", []),
                product_kws=_ROUTING.get("product_keywords", [])),

            # הודעה קבועה לריצוף ולחיפוי (בלי מחירים)
            "excluded_notice": nodes.excluded_notice,

            # סירוב מנומס לנושא שלא קשור לשיפוץ
            "refuse": nodes.refuse,

            # חיפוש במאגר הידע (RAG)
            "retrieve_knowledge": partial(nodes.retrieve_knowledge, index=_INDEX,
                                          top_k=_RAG.get("top_k", 4),
                                          min_score=_RAG.get("min_score", 2.0)),

            # חיפוש ברשת כשהמאגר לא עונה על השאלה
            "web_fallback": partial(nodes.web_fallback, broker=_BROKER,
                                    max_results=_WEB.get("max_results", 8),
                                    suffix=_WEB.get("knowledge_query_suffix", ""),
                                    mock=self.mock, **_SEARCH),

            # כתיבת התשובה לשאלת ידע, רק על סמך המידע שנמצא
            "answer_knowledge": partial(nodes.answer_knowledge, skills_text=_SKILLS_TEXT, **llm),

            # שמירת ידע קבוע חדש במאגר, אחרי תשובה שהגיעה מהרשת. כשמריצים השוואת מודלים
            # (model הועבר מבחוץ) לא לומדים, כדי שהבדיקות לא ישנו את המאגר
            "learn_knowledge": (lambda state: {}) if self.compare else partial(
                nodes.learn_knowledge, model=self.model, budget_tokens=_CFG["budget_tokens"],
                mock=self.mock, index=_INDEX, on_saved=reload_index),

            # חיפוש מחירים ברשת
            "search_prices": partial(nodes.search_prices, broker=_BROKER,
                                     max_results=_WEB.get("max_results", 8),
                                     suffix=_WEB.get("price_query_suffix", ""),
                                     mock=self.mock, **_SEARCH),

            # כניסה לדף של כל מוצר וקריאת המחיר וההובלה העדכניים ממנו
            "check_pages": partial(nodes.check_pages, mock=self.mock,
                                   enabled=_PAGES.get("enabled", True),
                                   max_per_shop=_PAGES.get("max_per_shop", 3)),

            # חילוץ מחירים מתוצאות החיפוש (המודל מחזיר JSON)
            "extract_prices": partial(nodes.extract_prices, model=self.model,
                                      budget_tokens=_CFG["budget_tokens"], mock=self.mock),

            # הבודק (Evaluator): פוסל כל מחיר שלא מופיע בפועל בדף, ומדרג לפי מידה ומחיר
            "evaluate_prices": nodes.evaluate_prices,

            # בניית תשובת המחירים: טבלה שנבנית בקוד + טיפ קצר מהמודל
            "compose_prices": partial(nodes.compose_prices, skills_text=_SKILLS_TEXT, **llm),
        }

        g = StateGraph(AgentState)

        # הוספת הצמתים לגרף. traced עוטף כל צומת כדי למדוד זמן ולהדפיס את שמו בזמן ריצה
        for name, fn in n.items():
            g.add_node(name, traced(name, fn, tracer))

        # --- התחלה: בדיקת קלט ואז סיווג ---
        g.add_edge(START, "guard_input")
        g.add_conditional_edges("guard_input", _after_input,
                                {"classify": "classify", "END": END})
        g.add_conditional_edges("classify", _after_classify, {
            "search_prices": "search_prices", "retrieve_knowledge": "retrieve_knowledge",
            "excluded_notice": "excluded_notice", "refuse": "refuse"})

        # --- מסלולים קצרים: הודעה קבועה וסיום ---
        g.add_edge("excluded_notice", END)
        g.add_edge("refuse", END)

        # --- מסלול שאלת ידע: מאגר -> (רשת אם צריך) -> תשובה -> (למידה) ---
        g.add_conditional_edges("retrieve_knowledge", _after_retrieve, {
            "answer_knowledge": "answer_knowledge", "web_fallback": "web_fallback"})
        g.add_edge("web_fallback", "answer_knowledge")
        g.add_conditional_edges("answer_knowledge", _after_answer, {
            "web_fallback": "web_fallback", "learn_knowledge": "learn_knowledge", "END": END})
        g.add_edge("learn_knowledge", END)

        # --- מסלול מחיר: חיפוש -> פתיחת הדפים -> חילוץ -> בדיקה -> (חיפוש חוזר אם צריך) -> תשובה ---
        g.add_edge("search_prices", "check_pages")
        g.add_edge("check_pages", "extract_prices")
        g.add_edge("extract_prices", "evaluate_prices")
        g.add_conditional_edges("evaluate_prices", _after_evaluate, {
            "search_prices": "search_prices", "compose_prices": "compose_prices"})
        g.add_edge("compose_prices", END)

        # MemorySaver שומר את מצב הגרף בזמן הריצה (נדרש ל-LangGraph)
        return g.compile(checkpointer=MemorySaver())


def make_agent(mock: bool | None = None, model: str | None = None) -> RenovationAgent:
    """יוצר מופע של הסוכן. זו הפונקציה שרשומה ב-registry.py ושה-CLI וה-evals קוראים לה."""
    return RenovationAgent(mock=mock, model=model)
