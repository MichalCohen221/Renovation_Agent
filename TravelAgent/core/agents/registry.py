"""Agent registry.

Maps agent names to their factory. Adding an agent = add its folder (graph.py +
agent.yaml) and register its factory here. The runtime/CLI/server discover agents
only through this registry.
"""

# הערה (עברית): מרשם האג'נטים. זו הנקודה היחידה שבה המערכת "מכירה" את האג'נטים הקיימים.
# כדי להוסיף אג'נט חדש: יוצרים לו תיקייה (graph.py + agent.yaml), מייבאים את ה-factory שלו
# ורושמים אותו במילון _REGISTRY למטה. ה-CLI, השרת וה-runtime מגלים אג'נטים רק דרך הקובץ הזה.

from __future__ import annotations

from typing import Callable

# ייבוא ה-factory (הפונקציה make_agent) של כל אג'נט.
# משתמשים ב-"as" כדי לתת לכל אחד שם ייחודי, כי כולם נקראים make_agent במקור.
from core.agents.device_guide.graph import make_agent as make_device_guide
from core.agents.news_writer.graph import make_agent as make_news_writer
from core.agents.onboarding_mentor.graph import make_agent as make_onboarding_mentor
from core.agents.plumber.graph import make_agent as make_plumber
from core.agents.travel_agent.graph import make_agent as make_travel_agent
from core.agents.workbench.graph import make_agent as make_workbench

# name -> factory(mock: bool | None) -> agent
# המפתח הוא שם האג'נט כפי שמופיע ב-CLI (--agent) וב-UI; הערך הוא פונקציה שבונה את האג'נט.
# פרמטר mock: כשהוא True האג'נט עובד עם מודל מדומה (בלי קריאה אמיתית ל-OpenRouter),
# ואם הוא None ההחלטה נקבעת לפי ההגדרות (למשל, אין מפתח API => מצב mock).
_REGISTRY: dict[str, Callable] = {
    "plumber": make_plumber,                      # יועץ אינסטלציה ישראלי (Q&A + Skill)
    "device_guide": make_device_guide,            # מדריך מכשירים (RAG מעל קורפוס מקומי)
    "news_writer": make_news_writer,              # כתיבת חדשות
    "workbench": make_workbench,                  # סביבת עבודה (workbench)
    "onboarding_mentor": make_onboarding_mentor,  # מנטור קליטה/הדרכה
    "travel_agent": make_travel_agent,            # סוכן נסיעות
}


def list_agents() -> list[str]:
    # מחזיר את שמות כל האג'נטים הרשומים, ממוינים לפי סדר אלפביתי.
    # משמש את `--list` ב-CLI ואת נקודת הקצה /agents בשרת.
    return sorted(_REGISTRY)


def get_agent(name: str, mock: bool | None = None):
    # בדיקה שהשם קיים במרשם; אם לא, זורקים שגיאה ברורה עם רשימת האג'נטים הזמינים.
    if name not in _REGISTRY:
        raise KeyError(f"unknown agent '{name}'. available: {', '.join(list_agents())}")
    # מפעילים את ה-factory של האג'נט שנבחר ומחזירים את האג'נט המוכן להרצה.
    return _REGISTRY[name](mock=mock)
