"""Alan — the Alchemist school agent runtime and plugin persona.

Day 1 creates the seams only: schema, models, artifact rendering, connector
and voice protocols, and the native-tool manifest.  There is deliberately no
orchestrator, no subagent and no write path in this package.

Hard rule for every module here: Alan **reads, explains, renders and
proposes**.  Nothing in ``alan/`` sends email, WhatsApp or a portal submission,
executes an approval, or mutates school data.  The only execution path remains
``POST /api/v1/approvals/{action_id}/execute`` driven by a named human.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0-day1"
