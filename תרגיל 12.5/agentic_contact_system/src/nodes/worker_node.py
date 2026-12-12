import json
from services.llm_service import call_llm
from prompts.prompts import WORKER_PROMPT
from models.worker_output import WorkerOutput


async def work(message: str, router_decision: dict) -> WorkerOutput:
    input_data = json.dumps({
        "message": message,
        "router": router_decision
    }, ensure_ascii=False)

    response = await call_llm(WORKER_PROMPT, input_data)

    return WorkerOutput(result=response)