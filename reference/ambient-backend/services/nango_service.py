"""Nango service for OAuth integrations.

Nango handles OAuth flows and token management for third-party integrations
like Notion. This service wraps the Nango SDK for use in our backend.
"""

from typing import Any

import httpx

from src.config import Settings


class NangoCredentials:
    """Credentials retrieved from Nango."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    @property
    def access_token(self) -> str:
        """Get the access token."""
        return self._data.get("access_token", "")

    @property
    def refresh_token(self) -> str | None:
        """Get the refresh token if available."""
        return self._data.get("refresh_token")

    @property
    def expires_at(self) -> str | None:
        """Get token expiration time."""
        return self._data.get("expires_at")

    @property
    def raw(self) -> dict[str, Any]:
        """Get raw credentials data."""
        return self._data


class NangoConnection:
    """A connection to a third-party service via Nango."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data
        self.credentials = NangoCredentials(data.get("credentials", {}))

    @property
    def connection_id(self) -> str:
        """Get the connection ID."""
        return self._data.get("connection_id", "")

    @property
    def provider_config_key(self) -> str:
        """Get the provider config key (integration name)."""
        return self._data.get("provider_config_key", "")

    @property
    def created_at(self) -> str | None:
        """Get connection creation time."""
        return self._data.get("created_at")

    @property
    def metadata(self) -> dict[str, Any]:
        """Get connection metadata."""
        return self._data.get("metadata", {})


class NangoService:
    """Service for interacting with Nango OAuth platform.

    Usage:
        nango = NangoService(settings)

        # Check if user has connected
        connected = await nango.is_connected("notion", user_id)

        # Get connection to make API calls
        connection = await nango.get_connection("notion", user_id)
        token = connection.credentials.access_token

        # Delete connection
        await nango.delete_connection("notion", user_id)
    """

    BASE_URL = "https://api.nango.dev"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._secret_key = settings.nango_secret_key
        self._public_key = settings.nango_public_key

        if not self._secret_key:
            print("[Nango] Warning: NANGO_SECRET_KEY not configured", flush=True)

    @property
    def is_configured(self) -> bool:
        """Check if Nango is configured."""
        return bool(self._secret_key)

    @property
    def public_key(self) -> str | None:
        """Get the public key for frontend OAuth flows."""
        return self._public_key

    def _headers(self) -> dict[str, str]:
        """Get headers for Nango API requests."""
        return {
            "Authorization": f"Bearer {self._secret_key}",
            "Content-Type": "application/json",
        }

    async def get_connection(
        self,
        integration: str,
        connection_id: str,
    ) -> NangoConnection | None:
        """Get a connection by integration name and connection ID.

        Args:
            integration: Integration name (e.g., "notion")
            connection_id: Connection ID (typically user_id)

        Returns:
            NangoConnection if found, None otherwise
        """
        if not self._secret_key:
            print("[Nango] Cannot get connection: secret key not configured", flush=True)
            return None

        url = f"{self.BASE_URL}/connection/{connection_id}"
        params = {"provider_config_key": integration}

        async with httpx.AsyncClient() as client:
            try:
                response = await client.get(
                    url,
                    params=params,
                    headers=self._headers(),
                    timeout=30.0,
                )

                if response.status_code == 404:
                    return None

                response.raise_for_status()
                data = response.json()
                return NangoConnection(data)

            except httpx.HTTPStatusError as e:
                print(f"[Nango] HTTP error getting connection: {e}", flush=True)
                return None
            except Exception as e:
                print(f"[Nango] Error getting connection: {e}", flush=True)
                return None

    async def is_connected(
        self,
        integration: str,
        connection_id: str,
    ) -> bool:
        """Check if a connection exists.

        Args:
            integration: Integration name (e.g., "notion")
            connection_id: Connection ID (typically user_id)

        Returns:
            True if connected, False otherwise
        """
        connection = await self.get_connection(integration, connection_id)
        return connection is not None

    async def list_connections(
        self,
        integration: str,
        end_user_id: str | None = None,
    ) -> list[NangoConnection]:
        """List all connections for an integration.

        Args:
            integration: Integration name (e.g., "notion")
            end_user_id: Optional end user ID to filter connections

        Returns:
            List of connections
        """
        if not self._secret_key:
            return []

        url = f"{self.BASE_URL}/connections"
        params: dict[str, str] = {}
        if end_user_id:
            params["endUserId"] = end_user_id

        async with httpx.AsyncClient() as client:
            try:
                response = await client.get(
                    url,
                    params=params,
                    headers=self._headers(),
                    timeout=30.0,
                )
                response.raise_for_status()
                data = response.json()

                connections = data.get("connections", [])
                print(f"[Nango] Raw connections from API: {len(connections)} total", flush=True)
                for c in connections:
                    print(f"[Nango] Raw: provider_config_key={c.get('provider_config_key')}, connection_id={c.get('connection_id')}, end_user={c.get('end_user')}", flush=True)
                # Filter by integration (provider_config_key) in code
                filtered = [
                    c for c in connections
                    if c.get("provider_config_key") == integration
                ]
                return [NangoConnection(c) for c in filtered]

            except Exception as e:
                print(f"[Nango] Error listing connections: {e}", flush=True)
                return []

    async def delete_connection(
        self,
        integration: str,
        connection_id: str,
    ) -> bool:
        """Delete a connection.

        Args:
            integration: Integration name (e.g., "notion")
            connection_id: Connection ID (typically user_id)

        Returns:
            True if deleted successfully, False otherwise
        """
        if not self._secret_key:
            return False

        url = f"{self.BASE_URL}/connection/{connection_id}"
        params = {"provider_config_key": integration}

        async with httpx.AsyncClient() as client:
            try:
                response = await client.delete(
                    url,
                    params=params,
                    headers=self._headers(),
                    timeout=30.0,
                )
                response.raise_for_status()
                print(f"[Nango] Deleted connection: {integration}/{connection_id}", flush=True)
                return True

            except Exception as e:
                print(f"[Nango] Error deleting connection: {e}", flush=True)
                return False

    async def set_connection_metadata(
        self,
        integration: str,
        connection_id: str,
        metadata: dict[str, Any],
    ) -> bool:
        """Set metadata on a connection.

        Args:
            integration: Integration name (e.g., "notion")
            connection_id: Connection ID (typically user_id)
            metadata: Metadata to set

        Returns:
            True if set successfully, False otherwise
        """
        if not self._secret_key:
            return False

        url = f"{self.BASE_URL}/connection/{connection_id}/metadata"
        params = {"provider_config_key": integration}

        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    url,
                    params=params,
                    headers=self._headers(),
                    json=metadata,
                    timeout=30.0,
                )
                response.raise_for_status()
                return True

            except Exception as e:
                print(f"[Nango] Error setting metadata: {e}", flush=True)
                return False

    async def get_fresh_access_token(
        self,
        integration: str,
        connection_id: str,
    ) -> str | None:
        """Get a fresh access token, refreshing if needed.

        Nango automatically handles token refresh, so this just gets the
        current token from the connection.

        Args:
            integration: Integration name (e.g., "notion")
            connection_id: Connection ID (typically user_id)

        Returns:
            Access token if available, None otherwise
        """
        connection = await self.get_connection(integration, connection_id)
        if connection:
            return connection.credentials.access_token
        return None

    async def create_connect_session(
        self,
        end_user_id: str,
        end_user_email: str | None = None,
        allowed_integrations: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Create a connect session for frontend OAuth flow.

        Nango deprecated public keys in favor of Connect Session Tokens.
        The backend creates a session, returns the token to frontend,
        and frontend uses that token to initiate OAuth.

        Args:
            end_user_id: Unique identifier for the end user
            end_user_email: Optional email for the end user
            allowed_integrations: Optional list of allowed integrations

        Returns:
            Dict with token, expires_at, connect_link if successful, None otherwise
        """
        if not self._secret_key:
            print("[Nango] Cannot create session: secret key not configured", flush=True)
            return None

        url = f"{self.BASE_URL}/connect/sessions"
        payload: dict[str, Any] = {
            "end_user": {"id": end_user_id}
        }
        if end_user_email:
            payload["end_user"]["email"] = end_user_email
        if allowed_integrations:
            payload["allowed_integrations"] = allowed_integrations

        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(
                    url,
                    headers=self._headers(),
                    json=payload,
                    timeout=30.0,
                )
                response.raise_for_status()
                return response.json().get("data")

            except httpx.HTTPStatusError as e:
                print(f"[Nango] HTTP error creating session: {e}", flush=True)
                return None
            except Exception as e:
                print(f"[Nango] Error creating session: {e}", flush=True)
                return None
