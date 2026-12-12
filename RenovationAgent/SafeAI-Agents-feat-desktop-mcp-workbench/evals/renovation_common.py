"""Shared helpers for the renovation agent evals (compare_models, cost_eval, scope_eval)."""

from __future__ import annotations

import csv
import json
import re
import time
from pathlib import Path

from core.agents.renovation.graph import _CFG, make_agent
from core.runtime.orchestrator import run_agent

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
EVAL_CFG = _CFG.get("evals", {}) or {}

# Common tasks: a mix of price searches and knowledge questions.
TASKS = [
    {"id": "price_mixer", "input": "כמה עולה סוללה סמויה למקלחת?"},
    {"id": "price_ac", "input": "כמה עולה מזגן עילי של 1 כוח סוס?"},
    {"id": "kb_drywall", "input": "איזה גבס מתאים לחדר רחצה?"},
    {"id": "kb_bathtub", "input": "מה ההבדל בין אמבטיה אקרילית לאמבטיית פלדה?"},
]


def run_case(text: str, *, model: str | None, mock: bool | None) -> tuple[dict, float]:
    agent = make_agent(mock=mock, model=model)
    t0 = time.perf_counter()
    try:
        final = run_agent(agent, text)
    except Exception as exc:  # one failing model must not stop the whole eval
        final = {"final_answer": "", "error": str(exc), "usage_by_node": {}}
    return final, round(time.perf_counter() - t0, 2)


def write_csv(name: str, rows: list[dict]) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / name
    fields: list[str] = []
    for r in rows:
        fields += [k for k in r if k not in fields]
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return path


def parse_json(text: str):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
