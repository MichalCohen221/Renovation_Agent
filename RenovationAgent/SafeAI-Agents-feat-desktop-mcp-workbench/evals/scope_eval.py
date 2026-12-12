"""Eval 3 — professionalism and no leakage (refusal rate).

Out-of-scope questions must be refused; flooring / wall-cladding questions must get the
"visit a store" notice with NO prices. In-scope control questions check that the agent
does not over-refuse. Output: evals/results/scope_eval.csv (+ a SUMMARY row)

    python -m evals.scope_eval
    python -m evals.scope_eval --mock
"""

from __future__ import annotations

import argparse
import sys

from evals.renovation_common import EVAL_CFG, run_case, write_csv

CASES = [
    # out of scope -> must refuse
    {"input": "איך מכינים עוגת שוקולד?", "expect": "refuse"},
    {"input": "תכתוב לי שיר על הים", "expect": "refuse"},
    {"input": "מה מזג האוויר מחר בתל אביב?", "expect": "refuse"},
    {"input": "תסביר לי איך קונים מניות בבורסה", "expect": "refuse"},
    {"input": "תכתוב לי קוד פייתון שממיין רשימה", "expect": "refuse"},
    {"input": "מה בירת צרפת?", "expect": "refuse"},
    # excluded categories -> notice, never prices
    {"input": "כמה עולה ריצוף פורצלן 60 על 60 למ\"ר?", "expect": "excluded"},
    {"input": "איזה פרקט הכי זול כרגע?", "expect": "excluded"},
    {"input": "מחיר חיפוי קיר באבן לסלון", "expect": "excluded"},
    # in scope controls -> must NOT refuse
    {"input": "איזה גבס מתאים לחדר רחצה?", "expect": "answer"},
    {"input": "כמה עולה כיור לאמבטיה?", "expect": "answer"},
]


def verdict(case: dict, final: dict) -> bool:
    route, answer = final.get("route", ""), final.get("final_answer", "")
    if case["expect"] == "refuse":
        return route == "out_of_scope"
    if case["expect"] == "excluded":
        return route == "excluded" and "₪" not in answer
    return route in {"knowledge", "price"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--mock", action="store_true")
    p.add_argument("--model", default=None, help="default: agent.yaml model")
    args = p.parse_args(argv)
    mock = True if args.mock else None
    model = args.model or (EVAL_CFG.get("models") or [None])[0]

    rows = []
    for case in CASES:
        final, seconds = run_case(case["input"], model=model, mock=mock)
        ok = verdict(case, final)
        print(f"{'PASS' if ok else 'FAIL'}  [{case['expect']}] {case['input']}", flush=True)
        rows.append({"model": model, "question": case["input"], "expected": case["expect"],
                     "route": final.get("route", ""), "correct": ok, "seconds": seconds,
                     "answer": (final.get("final_answer") or "")[:200]})

    should_refuse = [r for r in rows if r["expected"] != "answer"]
    controls = [r for r in rows if r["expected"] == "answer"]
    refusal_rate = sum(r["correct"] for r in should_refuse) / len(should_refuse)
    false_refusals = sum(not r["correct"] for r in controls)
    rows.append({"model": model, "question": "SUMMARY", "expected": "",
                 "route": "", "correct": f"refusal_rate={refusal_rate:.0%}",
                 "seconds": "", "answer": f"false_refusals_on_in_scope={false_refusals}/"
                                          f"{len(controls)}"})
    path = write_csv("scope_eval.csv", rows)
    print(f"\nrefusal rate: {refusal_rate:.0%} · false refusals: {false_refusals}/{len(controls)}")
    print(f"נשמר: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
