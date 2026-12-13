# עוזר שיפוץ (Renovation Agent) — פרויקט סיום

סוכן ממוקד לשיפוץ הבית, בעברית. הוא **עונה על שאלות שיפוץ** מתוך מאגר ידע (RAG) ומחיפוש
ברשת, ו**מחפש ומשווה מחירים** של מוצרי שיפוץ בישראל: אמבטיות, ברזים וסוללות סמויות, אביזרי
מקלחת, כרכובים, לוחות גבס, דשא סינטטי, כיורים, ארונות אמבטיה, מזגנים ועוד.
**ריצוף וחיפוי קירות לא נכללים**: הסוכן ממליץ לבקר בחנות פיזית ולא מציג מחירים.

## הרצה מהירה

```powershell
pip install -e ".[dev]"
copy .env.example .env        # ממלאים OPENROUTER_API_KEY ו-LANGSMITH_API_KEY
python -m agent.cli           # או: python -m agent.cli --mock (בלי מפתח ובלי רשת)
```

או מורידים את `agent.exe` מעמוד ה-Releases ומריצים אותו (המפתחות נקראים ממשתני הסביבה או
מקובץ `.env` שנמצא באותה תיקייה).

### הממשק בדפדפן

צריך שני חלונות PowerShell, שניהם בתיקיית הפרויקט.

```powershell
# חלון 1: השרת
.\.venv\Scripts\python.exe -m uvicorn core.server.app:app
```

```powershell
# חלון 2: הממשק
npm --prefix client run dev
```

ואז פותחים http://localhost:5173. בפעם הראשונה נרשמים עם אימייל וסיסמה. אם `MONGODB_URI` לא
מוגדר, המשתמשים נשמרים במחשב עצמו (`~/.ai-agents-desktop`). מפתח OpenRouter נקרא מ-`.env`.

השיחות, רשימת הקניות והעלויות נשמרות לבד באותה תיקייה (`conversations`), ונמצאות במסך תחת "שיחות
קודמות" עד שמוחקים אותן. לגיבוי או למעבר מחשב מעתיקים את כל התיקייה.

התקנה חד-פעמית במחשב חדש:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix client install
```

**מנוע החיפוש** נבחר ב-`core/agents/renovation/agent.yaml`, בשורה `backend:` שתחת `web:`:
`openrouter` (ברירת המחדל, עובד גם כש-DuckDuckGo חסום) או `duckduckgo`.

**בדיקת מחירים**: אחרי החיפוש הסוכן נכנס לדף המוצר בכל חנות וקורא ממנו את המחיר, את ההובלה ואת
המידה. מחיר שלא ניתן היה לאמת בדף מסומן "לא נבדק". ההגדרות תחת `web: product_pages:`.

### פקודות הצ'אט בטרמינל

פקודות בתוך הצ'אט: `עזרה`/`help`/`?`, `תפריט` (בחירת מוצר מרשימה), `קובץ <נתיב>` (רשימת קניות
מקובץ טקסט), `שמור` (מחירים ל-CSV, באישור), `תקציר` (ייצוא תקציר שיחה), `עדכון` (רענון מאגר
הידע), `עלות`, `יציאה`.

## ארכיטקטורה (LangGraph)

```
START → guard_input ──(חסום)──► END
            │
         classify   (שער מילות מפתח לריצוף/חיפוי + מסווג LLM)
   ┌────────┼──────────────┬──────────────┐
knowledge  price        excluded      out_of_scope
   │        │              │              │
retrieve_knowledge   search_prices   excluded_notice   refuse
   │ (אין התאמה במאגר)      │
web_fallback          extract_prices (LLM → JSON)
   │                        │
answer_knowledge      evaluate_prices  (Evaluator: פוסל מחיר שלא מופיע במקור)
                            │ (אין הצעות תקינות → חיפוש חוזר רחב יותר)
                      compose_prices   (טבלה נבנית בקוד, המודל מוסיף רק טיפ)
```

| דרישה | מימוש |
|---|---|
| GuardRails | `guard_input` + `SafeAIProxy` על כל קריאה למודל (קלט ופלט) |
| Gates | שער מילות מפתח לריצוף/חיפוי; שער אחרי ה-Evaluator שמחזיר לחיפוש נוסף |
| Evaluator | `evaluate_prices`: מחיר נשמר רק אם הוא מופיע בטקסט של אותה תוצאה |
| HITL | גרף העדכון של מאגר הידע עוצר ב-`interrupt()` ושואל [Y/N] לפני כתיבת קבצים; שמירת CSV ותקציר באישור |
| הרחבות | Web-Search (OpenRouter, או DuckDuckGo לפי `web.backend`) + RAG (BM25 עם הרחבת תחיליות בעברית) |
| LangSmith | `LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY` ב-`.env` — כל ריצת גרף נשלחת לניטור |
| Streaming | `[INFO] Entering Node: ...` בזמן אמת |
| עלויות | עלות לכל שלב ובסיום, כולל עלות תאורטית למודלים חינמיים |

### מאגר הידע ועדכון כל 4 חודשים

המסמכים נמצאים ב-`core/agents/renovation/corpus/*.md`. כל מסמך מסומן `static` (ידע מקצועי) או
`volatile` (מגמות, דגמים). מסמך `volatile` שעברו מאז עדכונו 120 יום (`rag.refresh_days`)
מוצע לעדכון בהפעלה.

**למידה אוטומטית**: שאלה שהמאגר לא ידע ונענתה מהרשת נשמרת לבד ב-`corpus/learned/`, רק החלק הקבוע
(איך מתקינים, מה צריך), בלי מחירים, חנויות ודגמים. רואים ומוחקים בלשונית "מאגר הידע". לכיבוי:
`rag.learn_from_web: false` ב-`agent.yaml`.

עדכון ידני או מתוזמן של מסמכי `volatile`:

```powershell
python -m core.agents.renovation.knowledge --check   # מה דורש עדכון
python -m core.agents.renovation.knowledge           # עדכון עם אישור [Y/N]
python -m core.agents.renovation.knowledge --yes     # למשימה מתוזמנת ב-Windows
```

## Evals

```powershell
python -m evals.compare_models   # השוואת מודלים: זמן + LLM-as-judge לפי evals/rubric.md
python -m evals.cost_eval        # עלות לכל שלב ועלות כוללת (כולל מודל בתשלום)
python -m evals.scope_eval       # שאלות מחוץ לתחום → refusal rate
```

התוצאות נשמרות ב-`evals/results/*.csv`. המודלים והשופט מוגדרים ב-`agent.yaml` תחת `evals`.

## מבנה

```
agent/            graph.py · nodes.py · tools.py · cli.py   (נקודת הכניסה של הפרויקט)
core/agents/renovation/
    agent.yaml    מודלים, קטגוריות, מילות ניתוב, תמחור, evals
    graph.py      הגרף  ·  nodes.py  הנודים  ·  knowledge.py  RAG + גרף העדכון
    cli.py        ממשק שורת הפקודה  ·  costs.py  חישוב עלויות
    corpus/       מאגר הידע  ·  skills/  כללי עבודה לסוכן
evals/            compare_models.py · cost_eval.py · scope_eval.py · rubric.md · results/
manifest.json · build_exe.ps1 · .env.example
```

## בניית agent.exe

```powershell
pip install -e ".[desktop]"
.\build_exe.ps1                 # → dist\agent.exe
```

---

# AI Agents Desktop

מערכת סוכני AI כתוכנת desktop. כל אג'נט הוא **workflow** מפורש (LangGraph) עם שליטה על כל
שלב, עובר דרך **guardrails**, ומשתמש בכלים בסגנון Anthropic (כרגע: **Skills** ו-**RAG**).
ספק המודל: **OpenRouter**.

ארכיטקטורה: ליבת **Python** (FastAPI sidecar) שאליה יתחבר בעתיד UI (Tauri). כרגע מריצים
דרך ה-CLI; השרת קיים כ-seam ל-UI.

## מצב נוכחי

שלושה אג'נטים עובדים, על אותו שלד:

| אג'נט | סוג | כלים | תיאור |
|-------|-----|------|-------|
| `plumber` | Q&A | Skill | יועץ אינסטלציה ישראלי, עם שאלות הבהרה ובטיחות |
| `device_guide` | RAG | RAG + Skill | מדריך מכשירים מבוסס קורפוס מקומי (md/txt/pdf) |
| `renovation` | Router + RAG + Web | RAG + Web + Skill | עוזר שיפוץ: שאלות ידע והשוואת מחירים (ללא ריצוף/חיפוי) |
| `news_writer` | Web | Web + Skill | מנסח הודעה חדשותית בעברית על חידושי AI מהשבוע האחרון, מבוסס חיפוש אינטרנט חי |

יכולות קיימות: workflow לכל אג'נט, tracing per-node, guardrails (מקומי + hook ל-SafeAI),
budget cap, לולאת שיחה רב-תורית, ו-eval harness (כולל תרחיש רב-תורי).

נדרש מינימום הגדרה: Python ‎3.10+‎ ומפתח OpenRouter.

## התקנה (Windows / PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
pip install pypdf          # לתמיכת PDF בקורפוס (אם עוד לא הותקן)
```

(macOS/Linux: `python3 -m venv .venv && source .venv/bin/activate && pip install -e .`)

הגדרת מפתח (PowerShell):
```powershell
$env:OPENROUTER_API_KEY = "sk-or-..."
```

## הרצה

```powershell
python -m core.cli --list                                   # רשימת אג'נטים
python -m core.cli --agent plumber "נזילה מתחת לכיור"          # שאלה בודדת
python -m core.cli --agent device_guide --chat               # שיחה רב-תורית
python -m core.cli --agent device_guide "מה המשמעות של קוד תקלה E1?"
```

ה-CLI מדפיס step-inspector (כל node + timing), את התשובה, וספירת טוקנים.

### השרת (ל-UI עתידי)
```powershell
uvicorn core.server.app:app --reload
# GET /agents | POST /run {"agent","question"} | WS /ws/run (stream אירועים)
```

### Evals
```powershell
python -m evals.runner --suite plumber
```

## מבנה הפרויקט (תמצית)

```
core/
  cli.py                 הרצה: שאלה בודדת + --chat
  server/app.py          FastAPI — seam ל-UI
  agents/
    registry.py          רישום אג'נטים (כאן מוסיפים אג'נט חדש)
    plumber/             graph.py + nodes.py + agent.yaml + skills/
    device_guide/        + corpus/  (קובצי המדריכים)
  runtime/               מנוע גנרי: orchestrator, state, events(tracing)
  tools/
    skills/              טעינת SKILL.md  (ממומש)
    rag/                 chunking + BM25 + load_corpus(md/txt/pdf)  (ממומש)
    mcp/ code_exec/ browser/   stubs לעתיד
  guardrails/            safeai_proxy (+ hook ל-SafeAI) + policies
  memory/short_term.py   חלון שיחה (היסטוריה רב-תורית)
  providers/openrouter.py client + budget
  security/              permissions (allowlist) + secrets
config/default.yaml      provider, budgets, SafeAI toggle, allowlist
evals/                   runner + datasets + suites (per-agent)
docs/FILE_GUIDE.md       מפת קבצים מפורטת — קראי אותה כדי להתמצא
CLAUDE.md                המסמך המייסד (מתאר את הארכיטקטורה המלאה)
```

תיעוד מפורט של כל קובץ חשוב: ראי **`docs/FILE_GUIDE.md`**.

## פעולות נפוצות

- **להחליף מודל**: ערכי `model:` ב-`core/agents/<agent>/agent.yaml`
  (לעברית איכותית מומלץ `anthropic/claude-sonnet-4.5` במקום `openrouter/free`).
- **לחבר מדריכים אמיתיים**: שימי קובצי `.pdf`/`.md`/`.txt` ב-
  `core/agents/device_guide/corpus/` (הסירי את קובצי הדוגמה).
- **להוסיף אג'נט**: ראי "הוספת אג'נט" ב-`docs/FILE_GUIDE.md`.
- **להפעיל SafeAI**: ב-`config/default.yaml` → `guardrails.safeai.enabled: true` + `url`.

## נטפרי / proxy שמסנן תעבורה

התיקון מובנה ב-`core/__init__.py` (משתמש ב-truststore — cert store של Windows). אם חסר,
התקיני `pip install truststore`. ראי הסבר מלא בתחתית הקובץ הזה בגרסה הקודמת או ב-FILE_GUIDE.

## מגבלות ידועות

- איכות העברית תלויה במודל; `openrouter/free` חלש יחסית.
- אחזור RAG לקסיקלי (BM25) עיוור-מורפולוגיה בעברית — דירוג לא תמיד מושלם; שדרוג עתידי =
  embeddings סמנטיים (מחליפים רק את `LexicalIndex` ב-`tools/rag/store.py`).
- PDF סרוק דורש OCR (לא נתמך); PDF עברי עלול לצאת הפוך (פתרון: python-bidi).
- חיפוש אינטרנט: עדיין לא ממומש (נדון; מתוכנן כטול `tools/web/` עם fallback ב-device_guide).