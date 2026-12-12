import json
from services.llm_service import call_llm
from prompts.prompts import EVALUATOR_PROMPT
from models.evaluator_result import EvaluatorResult


async def evaluate(worker_output: dict) -> EvaluatorResult:
    response = await call_llm(EVALUATOR_PROMPT, json.dumps(worker_output))

    data = json.loads(response)

    return EvaluatorResult(
        passed=data.get("passed", True),
        feedback=data.get("feedback", ""),
        needs_human=data.get("needs_human", False)
    )