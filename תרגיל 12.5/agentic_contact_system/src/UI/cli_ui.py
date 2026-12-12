"""
UI בסיסי - מריץ את המערכת מהטרמינל.
"""

from services.workflow_service import run
import asyncio

def start_ui():
    print("=== Agentic System ===")
    message = input("הכנס הודעה: ")

    task_id = asyncio.run(run(message))

    print(f"\nמשימה הסתיימה: {task_id}")


if __name__ == "__main__":
    start_ui()