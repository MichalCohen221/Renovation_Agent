"""
HITL - Human in the Loop
ממתין לאישור משתמש אמיתי.
"""

async def wait_for_human():
    input("אישור אנושי נדרש. לחץ Enter להמשיך...")
    return True