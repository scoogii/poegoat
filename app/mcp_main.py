"""Entry point of poegoat-mcp.exe, the Claude desktop app connector (see tradefinder_app/mcp)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from tradefinder_app.mcp.stdio_server import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
