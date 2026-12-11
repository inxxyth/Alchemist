"""Tenant (``school_id``) context for the current request / worker unit.

RBAC Phase C layer 1 (docs/RBAC-PLAN.md §5.1): the authenticated caller's
school is published once, here, so code that never sees a FastAPI ``Request``
— audit writes, worker loops, direct-connect modules — can stamp the
PostgreSQL ``app.current_tenant_id`` GUC that row-level security enforces.

This module is deliberately import-light: no database, no framework.  It is
a single ``ContextVar`` plus a context manager; ``db_config.pg_connect`` and
``main.get_pg_cursor`` read :func:`current_tenant` when they open a
connection/transaction.

Lifecycle:
* ``main.require_api_key`` sets the tenant from the verified session/API key
  before ``call_next`` and resets the token afterwards.
* Workers wrap one school's unit of work in :func:`tenant_scope`.
* Unset/empty means "no tenant in scope" — permissive RLS allows it, strict
  RLS denies it (see ``db_config``).
"""

from __future__ import annotations

import inspect
from contextlib import contextmanager
from contextvars import ContextVar, Token
from functools import wraps
from typing import Any, Callable, Iterator, Optional, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

_CURRENT_TENANT: ContextVar[str] = ContextVar(
    "msoe_current_tenant_id", default="")


def _normalise(school_id: Optional[str]) -> str:
    return str(school_id or "").strip()


def current_tenant() -> str:
    """The tenant in scope for this context, or ``""`` when none is set."""
    return _CURRENT_TENANT.get() or ""


def set_tenant(school_id: Optional[str]) -> Token:
    """Set the current tenant; returns a token for :func:`reset_tenant`."""
    return _CURRENT_TENANT.set(_normalise(school_id))


def reset_tenant(token: Token) -> None:
    """Restore the tenant value captured by :func:`set_tenant`."""
    _CURRENT_TENANT.reset(token)


@contextmanager
def tenant_scope(school_id: Optional[str]) -> Iterator[str]:
    """Run the block scoped to ``school_id`` (empty/None clears the tenant)."""
    token = _CURRENT_TENANT.set(_normalise(school_id))
    try:
        yield _CURRENT_TENANT.get()
    finally:
        _CURRENT_TENANT.reset(token)


def school_scoped(fn: F) -> F:
    """Run ``fn`` inside :func:`tenant_scope` of its ``school_id`` argument.

    The school is read from the bound signature (defaults applied), so
    positional and keyword callers both work.  When no usable ``school_id``
    is present the call runs unwrapped, preserving any ambient tenant —
    decorators must never *clear* a scope a caller deliberately set.
    """
    signature = inspect.signature(fn)

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        school: Any = None
        try:
            bound = signature.bind_partial(*args, **kwargs)
            bound.apply_defaults()
            school = bound.arguments.get("school_id")
        except Exception:
            school = None
        if school:
            with tenant_scope(str(school)):
                return fn(*args, **kwargs)
        return fn(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


__all__ = [
    "current_tenant",
    "reset_tenant",
    "school_scoped",
    "set_tenant",
    "tenant_scope",
]
