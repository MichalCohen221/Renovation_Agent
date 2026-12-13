"""Eval 1 — model comparison (time, answer quality, data quality, reliability).

Runs the same tasks on every model in agent.yaml -> evals.models. Time is measured
automatically; quality is scored 1–5 by ONE fixed judge model (evals.judge_model) using
evals/rubric.md. Output: evals/results/compare_models.csv

    python -m evals.compare_models            # real run (needs OPENROUTER_API_KEY)
    python -m evals.compare_models --mock     # plumbing check, no key / no network
"""

from __future__ import annotations

import argparse
import sys

from core.guardrails.safeai_proxy import SafeAIProxy
from core.providers.openrouter import OpenRouterProvider
from evals.renovation_common import EVAL_CFG, ROOT, TASKS, parse_json, run_case, write_csv

CRITERIA = ["relevance", "accuracy", "completeness", "format", "data_reliability", "overall"]


def judge(question: str, final: dict, *, judge_model: str, mock: bool | None) -> dict:
    provider = OpenRouterProvider(model=judge_model, max_output_tokens=300, mock=mock)
    if provider.mock:
        return {"reason": "mock — no judge"}
    rubric = (ROOT / "rubric.md").read_text(encoding="utf-8")
    sources = "\n".join(final.get("sources") or []) or "(אין)"
    context = (final.get("retrieved") or "")[:3000]
    user = (f"שאלת המשתמש:\n{question}\n\nתשובת הסוכן:\n{final.get('final_answer', '')}\n\n"
            f"מקורות:\n{sources}\n\nהקשר שהסוכן קיבל:\n{context}")
    try:
        res = SafeAIProxy(provider).complete([
            {"role": "system", "content": "אתה שופט קפדני. דרג לפי ה-rubric והחזר JSON בלבד.\n\n"
                                          + rubric},
            {"role": "user", "content": user}])
        return parse_json(res.text) or {"reason": "judge returned no JSON"}
    except Exception as exc:
        return {"reason": f"judge error: {exc}"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--mock", action="store_true")
    p.add_argument("--models", nargs="*", help="override evals.models")
    args = p.parse_args(argv)
    mock = True if args.mock else None
    models = args.models or EVAL_CFG.get("models", [])
    judge_model = EVAL_CFG.get("judge_model", models[0])

    rows = []
    for model in models:
        for task in TASKS:
            print(f"[{model}] {task['id']} ...", flush=True)
            final, seconds = run_case(task["input"], model=model, mock=mock)
            scores = judge(task["input"], final, judge_model=judge_model, mock=mock)
            rows.append({
                "model": model, "task": task["id"], "route": final.get("route", ""),
                "seconds": seconds, "error": final.get("error", ""),
                "offers_found": len(final.get("offers") or []),
                "sources": len(final.get("sources") or []),
                **{c: scores.get(c, "") for c in CRITERIA},
                "judge_model": judge_model, "judge_reason": scores.get("reason", ""),
            })
    path = write_csv("compare_models.csv", rows)
    print(f"\nנשמר: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
