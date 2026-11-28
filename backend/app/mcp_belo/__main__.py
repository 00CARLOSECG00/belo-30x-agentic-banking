"""CLI smoke-test runner for ``python -m app.mcp_belo``."""

from __future__ import annotations

import asyncio

from .services.executor import _run_quick_demo

if __name__ == "__main__":
    asyncio.run(_run_quick_demo())
