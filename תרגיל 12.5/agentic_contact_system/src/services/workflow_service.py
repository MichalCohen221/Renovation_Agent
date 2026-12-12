"""
מנהל את כל הזרימה של ה-Agent.
"""

import asyncio
from nodes.router_node import route
from nodes.worker_node import work
from nodes.evaluator_node import evaluate
from nodes.hitl_node import wait_for_human
from repository.task_repository import create_task, update_task

async def run(message: str):
    task_id = create_task({"message": message})

    router = await route(message)
    update_task(task_id, router=router.dump())

    worker = await work(message, router.dump())
    update_task(task_id, worker=worker.dump())

    evaluator = await evaluate(worker.dump())
    update_task(task_id, evaluator=evaluator.dump())

    if not evaluator.passed:
        await wait_for_human()

    update_task(task_id, state="done")
    return task_id