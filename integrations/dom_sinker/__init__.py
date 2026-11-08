"""Visual DOM sinker for API-less UAE education portals (Play #1)."""

from integrations.dom_sinker.mapper import (
    DOMParityMismatchError,
    PORTAL_SELECTOR_MAPS,
    PORTAL_TARGETS,
    resolve_form_fields,
)
from integrations.dom_sinker.sinker import DOMSinker, execute_sink

__all__ = [
    "DOMSinker",
    "DOMParityMismatchError",
    "PORTAL_SELECTOR_MAPS",
    "PORTAL_TARGETS",
    "execute_sink",
    "resolve_form_fields",
]
