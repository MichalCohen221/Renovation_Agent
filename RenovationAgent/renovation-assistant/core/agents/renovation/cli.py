"""Interactive Hebrew CLI for the renovation agent.

    python -m core.agents.renovation.cli            # chat (real model if a key is set)
    python -m core.agents.renovation.cli --mock     # no key, no network

Inside the chat:  עזרה/help/?  תפריט  קובץ <נתיב>  שמור  תקציר  עדכון  עלות  יציאה
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import sys
import traceback
from pathlib import Path

from dotenv import load_dotenv

from core.agents.renovation import costs, knowledge
from core.agents.renovation import graph as reno_graph
from core.providers.openrouter import OpenRouterProvider
from core.runtime.orchestrator import run_agent
from core.security.api_keys import resolve_openrouter_key

HELP = """
עוזר שיפוץ — מדריך קצר
─────────────────────
פשוט כותבים שאלה או בקשה, למשל:
  • איזה גבס מתאים לחדר רחצה?
  • כמה עולה סוללה סמויה למקלחת?
  • מה בטרנד בארונות אמבטיה?

פקודות:
  עזרה | help | ?        המדריך הזה
  תפריט | menu           בחירת מוצר מרשימה וחיפוש מחירים
  קובץ <נתיב> | file     חיפוש מחירים לכל שורה בקובץ טקסט (רשימת קניות)
  שמור | save            שמירת תוצאות המחירים האחרונות לקובץ CSV (באישור)
  תקציר | summary        ייצוא תקציר השיחה לקובץ טקסט
  עדכון | refresh        עדכון מאגר הידע (נושאים מתעדכנים כמו מגמות)
  עלות | cost            עלות ושימוש מצטברים בשיחה
  יציאה | exit           סיום

שימו לב: ריצוף וחיפוי קירות לא נכללים. במחירים ברשת בקטגוריות האלה אין אמינות,
ולכן עדיף לבקר בחנות פיזית.
"""

COMMANDS = {
    "help": {"עזרה", "help", "?", "h"},
    "menu": {"תפריט", "menu", "m"},
    "save": {"שמור", "save"},
    "summary": {"תקציר", "summary"},
    "refresh": {"עדכון", "refresh"},
    "cost": {"עלות", "cost"},
    "exit": {"יציאה", "exit", "quit", "q"},
}
FILE_PREFIXES = ("קובץ ", "file ")


def _cmd(text: str) -> str | None:
    low = text.strip().lower()
    for name, words in COMMANDS.items():
        if low in words:
            return name
    return None


def _yes(prompt: str) -> bool:
    try:
        return input(f"{prompt} [Y/N] > ").strip().lower() in {"y", "yes", "כ", "כן"}
    except (EOFError, KeyboardInterrupt):
        return False


def _print_event(ev: dict) -> None:
    """Streaming: show which node the agent is in, as it happens."""
    if ev["type"] == "node_start":
        print(f"[INFO] Entering Node: {ev['node']}", flush=True)
    elif ev["type"] == "node_end" and not ev["ok"]:
        print(f"[ERROR] Node {ev['node']} failed: {ev['error']}", flush=True)


def _fmt_usd(x: float) -> str:
    return f"${x:.6f}" if x < 0.01 else f"${x:.4f}"


def _print_cost(report: dict, title: str = "עלות ושימוש") -> None:
    print(f"\n── {title} ──")
    if not report["nodes"]:
        print("  לא היו קריאות למודל בשלב הזה.")
        return
    for r in report["nodes"]:
        print(f"  {r['node']:<18} {r['model']:<34} in={r['input_tokens']:<6} "
              f"out={r['output_tokens']:<6} {_fmt_usd(r['cost_usd'])} "
              f"(תאורטי {_fmt_usd(r['theoretical_cost_usd'])})")
    print(f"  סה\"כ: {report['input_tokens']} טוקנים נכנסים, {report['output_tokens']} יוצאים · "
          f"עלות בפועל {_fmt_usd(report['total_actual'])} · "
          f"תאורטית {_fmt_usd(report['total_theoretical'])}")


class Session:
    def __init__(self, mock: bool | None, out_dir: Path):
        self.mock = mock
        # import the agent directly (not via the registry): the registry also loads the
        # workbench agent, which starts MCP servers on import and slows startup a lot.
        self.agent = reno_graph.make_agent(mock=mock)
        self.history: list[dict] = []
        self.transcript: list[tuple[str, str]] = []
        self.last_offers: list[dict] = []
        self.last_product = ""
        self.usage_total: dict[str, dict] = {}
        self.out_dir = out_dir

    # --- one agent turn ---------------------------------------------------------------
    def ask(self, text: str, *, show_cost: bool = True) -> dict | None:
        try:
            final = run_agent(self.agent, text, history=self.history, on_event=_print_event)
        except KeyboardInterrupt:
            print("\nהפעולה בוטלה.")
            return None
        except Exception as exc:  # never dump a raw traceback on the user
            print(f"\n⚠️  שגיאה: {exc}")
            if os.environ.get("RENOVATION_DEBUG"):
                traceback.print_exc()
            print("אפשר לנסות שוב. להצגת פרטים מלאים הגדר RENOVATION_DEBUG=1.")
            return None

        answer = final.get("final_answer") or "(לא התקבלה תשובה)"
        print(f"\nעוזר השיפוץ>\n{answer}\n")
        if final.get("blocked") and final.get("block_reason"):
            print(f"[נחסם] {final['block_reason']}")

        if final.get("route") == "price":
            self.last_offers = final.get("offers") or []
            self.last_product = final.get("product_query", text)
            if self.last_offers:
                print("טיפ: אפשר לכתוב 'שמור' כדי לשמור את התוצאות לקובץ.")

        for node, u in (final.get("usage_by_node") or {}).items():
            acc = self.usage_total.setdefault(node, {"model": u["model"], "input_tokens": 0,
                                                     "output_tokens": 0})
            acc["input_tokens"] += u["input_tokens"]
            acc["output_tokens"] += u["output_tokens"]
        if show_cost:
            _print_cost(costs.cost_report(final.get("usage_by_node") or {}), "עלות הבקשה")

        if not final.get("blocked"):
            self.history += [{"role": "user", "content": text},
                             {"role": "assistant", "content": answer}]
            self.history = self.history[-12:]          # short window is enough here
        self.transcript.append((text, answer))
        return final

    # --- commands ---------------------------------------------------------------------
    def menu(self) -> None:
        cats = reno_graph.CATEGORIES
        print("\nבחר מוצר לחיפוש מחירים:")
        for i, c in enumerate(cats, start=1):
            print(f"  {i}. {c['name']}")
        print("  0. חזרה")
        choice = input("מספר > ").strip()
        if not choice.isdigit() or not (1 <= int(choice) <= len(cats)):
            return
        cat = cats[int(choice) - 1]
        extra = input(f"פרטים נוספים על {cat['name']} (מידה, סוג, דגם). Enter לדילוג > ").strip()
        self.ask(f"כמה עולה {cat['query']} {extra}".strip())

    def from_file(self, raw_path: str) -> None:
        path = Path(raw_path.strip().strip('"')).expanduser()
        if not path.is_file():
            print(f"⚠️  הקובץ לא נמצא: {path}")
            return
        try:
            lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()]
        except UnicodeDecodeError:
            print("⚠️  לא הצלחתי לקרוא את הקובץ. שמור אותו כטקסט בקידוד UTF-8.")
            return
        items = [ln for ln in lines if ln and not ln.startswith("#")][:15]
        if not items:
            print("⚠️  הקובץ ריק.")
            return
        print(f"נמצאו {len(items)} מוצרים בקובץ: {', '.join(items)}")
        if not _yes("לחפש מחירים לכולם?"):
            return
        collected = []
        for item in items:
            print(f"\n===== {item} =====")
            final = self.ask(f"כמה עולה {item}", show_cost=False)
            for o in (final or {}).get("offers") or []:
                collected.append({**o, "product": item})
        self.last_offers, self.last_product = collected, path.stem
        print(f"\nנאספו {len(collected)} הצעות מחיר. כתוב 'שמור' כדי לשמור אותן.")

    def save(self) -> None:
        if not self.last_offers:
            print("אין עדיין תוצאות מחירים לשמירה. חפש מוצר קודם.")
            return
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        target = self.out_dir / f"prices-{stamp}.csv"
        if not _yes(f"לשמור {len(self.last_offers)} הצעות לקובץ {target}?"):
            print("לא נשמר.")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", newline="", encoding="utf-8-sig") as fh:   # BOM: Excel + Hebrew
            w = csv.DictWriter(fh, fieldnames=["product", "title", "store", "price", "url"])
            w.writeheader()
            for o in self.last_offers:
                w.writerow({"product": o.get("product", self.last_product), "title": o["title"],
                            "store": o["store"], "price": o["price"], "url": o["url"]})
        print(f"נשמר: {target}")

    def summary(self) -> None:
        if not self.transcript:
            print("אין עדיין שיחה לסכם.")
            return
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        target = self.out_dir / f"summary-{stamp}.txt"
        if not _yes(f"לשמור תקציר שיחה לקובץ {target}?"):
            return
        body = self._llm_summary()
        lines = [f"תקציר שיחה עם עוזר השיפוץ · {dt.datetime.now():%d/%m/%Y %H:%M}", ""]
        if body:
            lines += ["תקציר:", body, ""]
        lines.append("השיחה:")
        for q, a in self.transcript:
            lines += [f"שאלה: {q}", f"תשובה: {a}", "-" * 40]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines), encoding="utf-8")
        print(f"נשמר: {target}")

    def _llm_summary(self) -> str:
        cfg = reno_graph._CFG
        provider = OpenRouterProvider(model=cfg["model"], max_output_tokens=400, mock=self.mock)
        if provider.mock:
            return ""
        convo = "\n".join(f"שאלה: {q}\nתשובה: {a}" for q, a in self.transcript)[-6000:]
        try:
            return provider.complete([
                {"role": "system", "content": "סכם בעברית, ב-5 נקודות לכל היותר, את השיחה עם "
                                              "עוזר השיפוץ: מה נשאל, אילו מוצרים ומחירים נמצאו, "
                                              "ומה הצעדים הבאים."},
                {"role": "user", "content": convo}]).text
        except Exception:
            return ""

    def refresh(self, *, only_if_stale: bool = False) -> None:
        stale = knowledge.stale_docs(knowledge.CORPUS_DIR, knowledge.REFRESH_DAYS)
        if only_if_stale and not stale:
            return
        if stale:
            print(f"\nיש {len(stale)} נושאים במאגר הידע שלא עודכנו יותר מ-4 חודשים:")
            for d in stale:
                print(f"  - {d['title']} (לפני {d['age_days']} ימים)")
        elif not _yes("מאגר הידע מעודכן. לעדכן בכל זאת את הנושאים המתעדכנים?"):
            return
        result = knowledge.run_refresh(knowledge.ask_yes_no, force=not stale, mock=self.mock)
        for s in result.get("skipped", []):
            print(f"דילוג: {s}")
        for t in result.get("written", []):
            print(f"עודכן: {t}")
        if result.get("written"):
            reno_graph.reload_index()

    def cost(self) -> None:
        _print_cost(costs.cost_report(self.usage_total), "עלות מצטברת בשיחה")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")       # Hebrew on the Windows console
        except Exception:
            pass
    # .env next to agent.exe (packaged) or in the current folder, then the default lookup
    places = [Path.cwd() / ".env"]
    if getattr(sys, "frozen", False):
        places.insert(0, Path(sys.executable).parent / ".env")
    for env_file in places:
        if env_file.is_file():
            load_dotenv(env_file, override=False)
    load_dotenv(override=False)

    p = argparse.ArgumentParser(description="עוזר שיפוץ — ממשק שורת פקודה")
    p.add_argument("--mock", action="store_true", help="בלי מפתח ובלי רשת (הדגמה)")
    p.add_argument("--out", default=str(Path.home() / "RenovationAgent"),
                   help="תיקייה לשמירת קבצי מחירים ותקצירים")
    args = p.parse_args(argv)

    mock = True if args.mock else None
    print("=" * 52)
    print("  עוזר שיפוץ · חיפוש מוצרים, השוואת מחירים וייעוץ")
    print("=" * 52)
    if mock or not resolve_openrouter_key():
        print("ℹ️  אין מפתח OpenRouter (או שהופעל --mock): התשובות הן הדגמה בלבד.")
    if os.environ.get("LANGSMITH_TRACING", "").lower() == "true" and \
            os.environ.get("LANGSMITH_API_KEY"):
        print(f"ℹ️  ניטור LangSmith פעיל (פרויקט: {os.environ.get('LANGSMITH_PROJECT', 'default')}).")
    print("כתוב 'עזרה' לרשימת הפקודות.\n")

    session = Session(mock, Path(args.out).expanduser())
    session.refresh(only_if_stale=True)

    while True:
        try:
            text = input("אתה> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        cmd = _cmd(text)
        if cmd == "exit":
            break
        if cmd == "help":
            print(HELP)
        elif cmd == "menu":
            session.menu()
        elif cmd == "save":
            session.save()
        elif cmd == "summary":
            session.summary()
        elif cmd == "refresh":
            session.refresh()
        elif cmd == "cost":
            session.cost()
        elif text.lower().startswith(FILE_PREFIXES):
            session.from_file(text.split(" ", 1)[1])
        else:
            session.ask(text)

    session.cost()
    print("להתראות ובהצלחה בשיפוץ!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
