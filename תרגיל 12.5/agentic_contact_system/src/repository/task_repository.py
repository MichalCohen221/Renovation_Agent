"""
אחסון משימות בזיכרון (כמו DB פשוט).
"""

_tasks = {}
_counter = 0

def create_task(data):
    global _counter
    _counter += 1
    task_id = f"task-{_counter}"
    _tasks[task_id] = {"state": "created", **data}
    return task_id


def update_task(task_id, **kwargs):
    _tasks[task_id].update(kwargs)


def get_task(task_id):
    return _tasks.get(task_id)