"""Alan — the Alchemist school agent runtime and plugin persona.

Artificial Intelligence is THE CORE MAIN MOAT, BODY AND SERVICE for THIS COMPANY.

Day 1 created the seams: schema, models, artifact rendering, connector and
voice protocols, and the native-tool manifest.  Day 2 adds the chat spine, the
evidence contract and the deterministic read-only concierge.  There is still no
subagent, no send and no write path in this package.

Hard rule for every module here: Alan **reads, explains, renders and
proposes**.  Nothing in ``alan/`` sends email, WhatsApp or a portal submission,
executes an approval, or mutates school data.  The only execution path remains
``POST /api/v1/approvals/{action_id}/execute`` driven by a named human.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.2.0-day2"
