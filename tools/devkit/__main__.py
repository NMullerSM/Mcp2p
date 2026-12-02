"""`python -m tools.devkit` arranca el servidor MCP `mcp2p-devkit` por stdio."""

from __future__ import annotations

import sys

from tools.devkit.mcp_server import serve


def main() -> int:
    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
