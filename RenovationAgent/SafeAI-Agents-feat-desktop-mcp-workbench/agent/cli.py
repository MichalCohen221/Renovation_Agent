"""CLI entrypoint (also the PyInstaller entry for agent.exe).

    python -m agent.cli
    python -m agent.cli --mock
"""

import sys

from core.agents.renovation.cli import main

if __name__ == "__main__":
    sys.exit(main())
