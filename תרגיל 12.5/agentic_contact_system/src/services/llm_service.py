"""
שכבת חיבור ל-OpenAI API
אחראית על שליחת פרומפטים וקבלת תשובה מהמודל
"""

import os
from openai import OpenAI

# יצירת קליינט חד פעמי
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))


async def call_llm(prompt: str, input_data: str) -> str:
    """
    שולח בקשה ל-LLM ומחזיר תשובה.

    prompt - הוראות מערכת (SYSTEM)
    input_data - הודעת משתמש
    """

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": input_data},
        ],
        temperature=0.3,
    )

    return response.choices[0].message.content