"""Request-scoped organization context for multi-tenant isolation.

This module provides automatic org_id filtering throughout the request lifecycle.
The auth middleware sets the context, and all data access methods use it automatically.

Usage:
    # Set context (done by auth middleware)
    OrgContext.set(org_id)

    # Get context (raises if not set - catches missed auth)
    org_id = OrgContext.get()

    # Get context optionally (returns None if not set)
    org_id = OrgContext.get_optional()
"""

from contextvars import ContextVar
from typing import Optional

_current_org_id: ContextVar[Optional[str]] = ContextVar("current_org_id", default=None)


class OrgContext:
    """Request-scoped organization context.

    Uses Python's contextvars for async-safe, request-isolated state.
    Each async task/request gets its own copy of the context.
    """

    @staticmethod
    def set(org_id: str) -> None:
        """Set the current organization ID for this request.

        Called by auth middleware after resolving the user's org.
        """
        _current_org_id.set(org_id)

    @staticmethod
    def get() -> str:
        """Get the current organization ID.

        Raises:
            RuntimeError: If OrgContext was not set (auth middleware didn't run)

        Returns:
            The organization ID for the current request.
        """
        org_id = _current_org_id.get()
        if org_id is None:
            raise RuntimeError("OrgContext not set - ensure auth middleware ran")
        return org_id

    @staticmethod
    def get_optional() -> Optional[str]:
        """Get the current organization ID if set, otherwise None.

        Use this for operations that can work with or without org context,
        such as background jobs or system-level operations.

        Returns:
            The organization ID if set, otherwise None.
        """
        return _current_org_id.get()

    @staticmethod
    def clear() -> None:
        """Clear the current organization context.

        Used for testing or when switching org context explicitly.
        """
        _current_org_id.set(None)
