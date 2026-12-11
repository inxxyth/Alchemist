"""Google Classroom read-only connector (PROD-READINESS-PLAN §2, Phase I1).

Discovery goes through :data:`connectors.INTEGRATION_REGISTRY`; importing this
package is cheap and side-effect free.  See ``connector.py`` for the read
surface, tenant rules and the no-write guarantee.
"""

from connectors.classroom.connector import (
    CLASSROOM_BASE,
    CLASSROOM_SCOPES,
    ClassroomAuthError,
    ClassroomError,
    ClassroomMalformedResponseError,
    ClassroomNotFoundError,
    ClassroomRateLimitedError,
    ClassroomResult,
    ClassroomTenantError,
    GoogleClassroomConnector,
    TokenProvider,
    Transport,
)

__all__ = [
    "CLASSROOM_BASE",
    "CLASSROOM_SCOPES",
    "ClassroomAuthError",
    "ClassroomError",
    "ClassroomMalformedResponseError",
    "ClassroomNotFoundError",
    "ClassroomRateLimitedError",
    "ClassroomResult",
    "ClassroomTenantError",
    "GoogleClassroomConnector",
    "TokenProvider",
    "Transport",
]
