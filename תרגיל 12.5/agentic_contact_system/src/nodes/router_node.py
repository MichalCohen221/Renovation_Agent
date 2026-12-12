import json
from services.llm_service import call_llm
from prompts.prompts import ROUTER_PROMPT
from models.router_decision import RouterDecision


async def route(message: str) -> RouterDecision:
    response = await call_llm(ROUTER_PROMPT, message)

    data = json.loads(response)

    return RouterDecision(
        category=data.get("category", "support"),
        requires_human=data.get("requires_human", False)
    )