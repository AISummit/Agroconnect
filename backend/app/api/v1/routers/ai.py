"""AI orchestration router (thin alias).

The implementation lives in :mod:`app.ai.orchestration.router` so the endpoint
surface sits next to the graph/service it drives. ``app.api.v1.router`` mounts
``router`` from here.
"""
from __future__ import annotations

from app.ai.orchestration.router import router  # noqa: F401

__all__ = ["router"]
