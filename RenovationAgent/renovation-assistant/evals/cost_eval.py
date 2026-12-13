"""Eval 2 — cost per step and total, for common tasks.

Includes at least one paid model (agent.yaml -> evals.models). For free models the report
also shows the theoretical cost at an equivalent paid rate, next to the actual cost (0).
Output: evals/results/cost_eval.csv (one row per node, plus a TOTAL row per task/model)

    python -m evals.cost_eval
    python -m evals.cost_eval --mock
"""

from __future__ import annotations

import argparse
import sys

from core.agents.renovation import costs
from evals.renovation_common import EVAL_CFG, TASKS, run_case, write_csv


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--mock", action="store_true")
    p.add_argument("--models", nargs="*")
    args = p.parse_args(argv)
    mock = True if args.mock else None
    models = args.models or EVAL_CFG.get("models", [])

    rows = []
    for model in models:
        for task in TASKS:
            print(f"[{model}] {task['id']} ...", flush=True)
            final, seconds = run_case(task["input"], model=model, mock=mock)
            rep = costs.cost_report(final.get("usage_by_node") or {})
            for n in rep["nodes"]:
                rows.append({"model": model, "task": task["id"], "step": n["node"],
                             "input_tokens": n["input_tokens"],
                             "output_tokens": n["output_tokens"],
                             "cost_usd": round(n["cost_usd"], 8),
                             "theoretical_cost_usd": round(n["theoretical_cost_usd"], 8),
                             "seconds": "", "error": ""})
            rows.append({"model": model, "task": task["id"], "step": "TOTAL",
                         "input_tokens": rep["input_tokens"],
                         "output_tokens": rep["output_tokens"],
                         "cost_usd": round(rep["total_actual"], 8),
                         "theoretical_cost_usd": round(rep["total_theoretical"], 8),
                         "seconds": seconds, "error": final.get("error", "")})
    path = write_csv("cost_eval.csv", rows)
    print(f"\nנשמר: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
