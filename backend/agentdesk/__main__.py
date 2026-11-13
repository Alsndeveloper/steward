"""Command-line entry point: python -m agentdesk "your request" """

from __future__ import annotations

import asyncio
import sys

from .orchestrator import run


def main() -> None:
    if len(sys.argv) < 2:
        print('Usage: python -m agentdesk "your request"')
        sys.exit(1)
    asyncio.run(run(" ".join(sys.argv[1:])))


if __name__ == "__main__":
    main()
