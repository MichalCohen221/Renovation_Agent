"""Start the web UI of the renovation agent in the browser.

    python -m agent.ui            # real model if an OpenRouter key is set
    python -m agent.ui --mock     # demo mode: no key, no network
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).with_name("ui_app.py")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="עוזר שיפוץ: ממשק גרפי בדפדפן")
    p.add_argument("--mock", action="store_true", help="מצב הדגמה: בלי מפתח ובלי רשת")
    p.add_argument("--port", type=int, default=8501)
    args = p.parse_args(argv)

    # Streamlit asks for an e-mail on its very first run and waits in the console.
    # An empty credentials file (what Streamlit itself writes) skips that question.
    cred = Path.home() / ".streamlit" / "credentials.toml"
    if not cred.exists():
        cred.parent.mkdir(parents=True, exist_ok=True)
        cred.write_text('[general]\nemail = ""\n', encoding="utf-8")

    print("עוזר השיפוץ נפתח בדפדפן. לסגירה: Ctrl+C בחלון הזה.")
    env = dict(os.environ)
    if args.mock:
        env["RENOVATION_MOCK"] = "1"
    cmd = [sys.executable, "-m", "streamlit", "run", str(APP),
           "--server.port", str(args.port),
           "--browser.gatherUsageStats", "false",
           "--theme.base", "light"]
    try:
        return subprocess.call(cmd, env=env, cwd=APP.parent.parent)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
