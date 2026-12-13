# FILE_GUIDE — מפת הקבצים החשובים

מסמך התמצאות לפרויקט. עבור כל קובץ: מה תפקידו, ומתי תיגעי בו. מסומן **[ממומש]** /
**[stub]** כדי שתדעי מה עובד ומה שמור לעתיד.

---

## נקודות כניסה

### `core/cli.py` [ממומש]
הדרך להריץ אג'נט. תומך בשאלה בודדת, ב-`--chat` (לולאה רב-תורית), וב-`--list`.
מדפיס step-inspector (node + timing), תשובה, וספירת טוקנים.
**תיגעי בו** כדי לשנות חוויית ההרצה ב-CLI.

### `core/server/app.py` [ממומש]
FastAPI sidecar — ה-seam שאליו יתחבר ה-UI. Endpoints:
- `POST /auth/register` — הרשמה, מחזיר JWT (ציבורי)
- `POST /auth/login` — כניסה, מחזיר JWT (ציבורי)
- `GET /agents` — רשימת אג'נטים (דורש JWT)
- `POST /run` — הרצת אג'נט + רישום שימוש (דורש JWT)
- `WS /ws/run?token=...` — stream בזמן אמת (דורש JWT כ-query param)

**תיגעי בו** כשתוסיפי endpoints או תשני את לוגיקת האימות.

### `core/server/renovation.py` [ממומש]
ה-endpoints של מסך עוזר השיפוץ: רשימת המוצרים (מ-`agent.yaml`), דוח עלות, תקציר שיחה, ועדכון
מאגר הידע בשני שלבים (הכנת טיוטה, ואז אישור או ביטול). השיחה עצמה עוברת ב-`/ws/run` הרגיל.

### `client/src/screens/Renovation.tsx` [ממומש]
מסך עוזר השיפוץ, נפתח מיד אחרי הכניסה. החלקים שלו ב-`client/src/components/renovation/`, העיצוב
ב-`client/src/renovation.css`, הקריאות לשרת ב-`client/src/apiRenovation.ts`.

### `core/memory/conversations.py` [ממומש]
השיחות השמורות, רשימת הקניות והעלויות, בקובצי JSON בתיקייה `~/.ai-agents-desktop/conversations`.
המסך שומר לבד דרך `client/src/useAutosave.ts`, והרשימה נמצאת ב-`HistoryPanel.tsx`.

### `core/agents/renovation/learning.py` [ממומש]
הידע שהסוכן לומד לבד מתשובות מהרשת: מה נשמר, איפה (`corpus/learned/`), מניעת כפילויות ומחיקה.

### `core/tools/web/product_page.py` [ממומש]
פותח דף מוצר בחנות וקורא ממנו מחיר ודמי משלוח עדכניים. מכבד `robots.txt` ולא עוקף חסימות.
`core/agents/renovation/offers.py` מזהה בטקסט מידות, דמי הובלה ותקציב, בלי מודל.

### `core/__init__.py` [ממומש] — חשוב לסביבה שלך
רץ אוטומטית בכל ייבוא של החבילה ומגדיר TLS לעבודה מאחורי נטפרי (truststore → cert store
של Windows; fallback שמרכך את בדיקת ה-keyUsage). כיבוי: AGENTS_NO_TLS_FIX=1.
**בדרך כלל לא תיגעי בו** — הוא פשוט גורם לרשת לעבוד מאחורי המסנן.

---

## הליבה הגנרית — `core/runtime/` [ממומש]

מנוע שמריץ כל אג'נט. **אג'נט-אגנוסטי — אין כאן לוגיקה ספציפית לאג'נט.**

- `orchestrator.py` — `run_agent(agent, user_input, history=...)` מריץ את הגרף, עוטף כל
  node ב-tracing, ומחזיר את ה-state הסופי + ה-trace. `traced()` הוא העוטף.
- `state.py` — סכמת ה-state המשותפת (`AgentState`). שדות עיקריים: user_input,
  messages, history (רב-תורי), draft_answer, final_answer, blocked,
  retrieved+sources (ל-RAG), usage, trace.
  **תיגעי בו** כשאג'נט חדש צריך שדה state חדש.
- `events.py` — `Tracer` שאוסף אירועי node (start/end + timing). מזין את ה-inspector
  ואת ה-WS.

---

## האג'נטים — `core/agents/`

### `registry.py` [ממומש] — כאן מוסיפים אג'נט
ממפה שם → factory. ה-CLI/השרת/ה-evals מגלים אג'נטים רק דרך הקובץ הזה.

### דפוס האג'נט: `<agent>/graph.py` + `nodes.py` + `agent.yaml`
- `agent.yaml` — קונפיג דקלרטיבי: model, max_output_tokens, budget_tokens,
  tools, skills, guardrails. **הוספת/שינוי אג'נט = עריכת YAML, לא הרצת קוד.**
- `graph.py` — בונה את ה-LangGraph workflow (nodes, edges, conditional routing,
  checkpointer). טוען skills/קורפוס פעם אחת בייבוא.
- `nodes.py` — פונקציות השלבים. כל node מקבל state ומחזיר עדכון חלקי. כל I/O למודל
  עובר דרך SafeAIProxy, לעולם לא ישירות ל-provider.

### `plumber/` [ממומש] — אג'נט ייחוס (Q&A)
גרף: guard_input → generate. משתמש בסקיל israeli-plumbing. הכי פשוט — בלי כלים.

### `device_guide/` [ממומש] — אג'נט RAG
גרף: guard_input → retrieve → answer. retrieve מאחזר מהקורפוס המקומי, answer
מבסס את התשובה על הקטעים שאוחזרו.
- `corpus/` — **קובצי המדריכים** (md/txt/pdf). כרגע שני מדריכי דוגמה. **החליפי בשלך.**
- `skills/device-manuals/SKILL.md` — מורה לאג'נט לבסס על המקורות בלבד, לצטט מקור, ולבקש
  דגם אם חסר.

---

## הכלים — `core/tools/`

### `skills/` [ממומש]
load_skills(agent_dir, names) טוען SKILL.md מ-`<agent>/skills/<name>/` ומזריק ל-prompt.
דומה ל-RAG ברעיון (הזרקת טקסט ל-context), אבל סטטי וידוע מראש.

### `web/` [ממומש]
`search.py` — חיפוש DuckDuckGo. `openrouter_search.py` — החיפוש המובנה של OpenRouter (יוצא רק
ל-openrouter.ai). סוכן השיפוץ בוחר ביניהם ב-`web.backend` ב-`agent.yaml` שלו.

### `rag/store.py` [ממומש]
לב ה-RAG: chunk_text (פיצול לפי פסקאות), load_corpus (טוען md/txt/**pdf**),
extract_pdf_text (pypdf), ו-LexicalIndex (אחזור BM25, פייתון טהור).
**תיגעי בו** כדי: לשנות chunking, להוסיף פורמטים, או — בעתיד — להחליף LexicalIndex
באינדקס embeddings סמנטי (בלי לגעת באג'נט).

### `mcp/`, `code_exec/`, `browser/` [stub]
מתועדים אך לא ממומשים. כל אחד יתחבר כשיהיה אג'נט שזקוק לו.
(החלטת ארכיטקטורה: טולס מקומיים כברירת מחדל; MCP רק בקצוות — צריכת שרת קיים, בידוד
יכולת מסוכנת, או חשיפת יכולת לשימוש חוזר.)

---

## Guardrails — `core/guardrails/` [ממומש]
- `safeai_proxy.py` — **כל I/O למודל עובר כאן.** עוטף את ה-provider, מריץ קלט ופלט דרך
  policies מקומיים, ויש hook ל-gateway של SafeAI (כבוי כברירת מחדל; מפעילים ב-config).
- `policies.py` — בדיקות מקומיות זולות (קלט/פלט ריק, אורך).

## Provider — `core/providers/openrouter.py` [ממומש]
ה-client היחיד למודל. תומך budget cap (BudgetExceeded) ומצב mock (נופל אליו אם אין
מפתח). **הערה:** ה-mock נשאר לנוחות הרצה ללא מפתח; אם הוא מפריע אפשר להסירו.

## Memory — `core/memory/short_term.py` [ממומש]
build_messages(system, user_input, history) — בונה את רשימת ההודעות כולל היסטוריה
רב-תורית. (long-term/semantic memory — עתידי.)

## Auth — `core/auth/` [ממומש]
מודול אימות משתמשים מלא, מחובר ל-MongoDB Atlas.
- `mongo.py` — singleton client ל-Atlas; `users_collection()` עם unique index על email.
- `local_store.py` — כש-`MONGODB_URI` לא מוגדר: משתמשים בקובץ מקומי (`~/.ai-agents-desktop`).
- `models.py` — סכמות: `UserRegister`, `UserLogin`, `TokenResponse`.
- `service.py` — `register_user` (bcrypt hash + insert), `login_user` (verify + רישום login event),
  `record_usage` (push שימוש לאג'נט), `create_token`/`decode_token` (JWT, תוקף שבוע).

**נתונים שנשמרים ב-MongoDB לכל משתמש:**
```json
{ "email": "...", "password_hash": "...", "created_at": "...",
  "logins": [{"timestamp": "...", "ip": "..."}],
  "usage":  [{"timestamp": "...", "agent": "..."}] }
```
**תיגעי ב-service.py** כשתרצי להוסיף שדות סטטיסטיקה.

## Security — `core/security/` [ממומש בסיסי]
- `permissions.py` — PermissionBroker עם domain allowlist ו-authorize_url/fs. ייכנס
  לפעולה כשיהיה כלי רשת/קבצים (למשל חיפוש אינטרנט).
- `secrets.py` — קריאת מפתחות מ-env + טעינת config/default.yaml.

## Observability — `core/observability/tracing.py` [stub]
ה-Tracer כבר אוסף timing; הקובץ הזה הוא ה-seam לייצוא ל-LangSmith/OTel (no-op כרגע).

---

## Evals — `evals/` [ממומש]
- `runner.py` — מריץ אג'נט מול dataset, מנקד מול checks. תומך **תרחישים רב-תוריים**
  (turns) שנושאים היסטוריה, ובדיקות per-turn. CI-friendly (exit code).
- `suites/<agent>.py` — פונקציות הבדיקה לאותו אג'נט.
- `datasets/<agent>.yaml` — קלטים + checks.

---

## קונפיג ותלויות

- `config/default.yaml` — provider, budgets, toggle ל-SafeAI, domain allowlist.
- `pyproject.toml` — תלויות (langgraph, httpx, pydantic, pyyaml, fastapi, uvicorn,
  python-dotenv, truststore, pypdf, **pymongo, python-jose, passlib**). התקנה: `pip install -e .`
- `.env.example` — תבנית למפתחות: `OPENROUTER_API_KEY`, `MONGODB_URI`, `MONGODB_DB`, `JWT_SECRET`.
- `CLAUDE.md` — המסמך המייסד; מתאר את הארכיטקטורה המלאה והעקרונות (כולל שכבות שעוד לא
  מומשו). שימי לב: נכתב כתכנון-יעד, אז חלקים ממנו עדיין stubs בקוד.

---

## הוספת אג'נט חדש (צ'ק-ליסט)

1. צרי `core/agents/<name>/` עם graph.py, nodes.py, agent.yaml.
2. הגדירי state נדרש (הוסיפי שדות ל-runtime/state.py אם צריך).
3. רשמי factory ב-core/agents/registry.py.
4. אם צריך ידע תחום → הוסיפי skills/<name>/SKILL.md ורשמי ב-agent.yaml.
5. אם צריך אחזור → השתמשי ב-tools/rag + תיקיית corpus/.
6. הוסיפי evals/suites/<name>.py + evals/datasets/<name>.yaml.
7. האג'נט "מוכן" כשהוא עובר את ה-eval suite שלו.

## הזרימה מקצה לקצה (לזכור)
cli/server → run_agent (orchestrator) → graph של האג'נט → nodes → SafeAIProxy →
OpenRouter, כשה-Tracer אוסף timing בכל שלב וה-state נושא את התוצאה.