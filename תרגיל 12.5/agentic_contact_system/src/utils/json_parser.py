"""
כלי עזר לפענוח JSON מהמודל בצורה עמידה לשגיאות.
"""

import json


def safe_parse(response: str) -> dict:
    """
    מנסה לפרסר JSON גם אם המודל החזיר טקסט מלוכלך.
    """

    try:
        return json.loads(response)
    except Exception:
        start = response.find("{")
        end = response.rfind("}") + 1

        if start == -1 or end == -1:
            return {}

        return json.loads(response[start:end])