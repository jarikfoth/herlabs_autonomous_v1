"""Notion API client using Nango for authentication.

This client wraps the Notion API and uses Nango-managed OAuth tokens
for authentication. It handles rate limiting and block fetching.
"""

import asyncio
from typing import Any

import httpx

from src.models.notion import (
    NotionBlock,
    NotionDatabase,
    NotionPage,
    NotionProperty,
)
from src.services.nango_service import NangoService


# Notion API configuration
NOTION_API_VERSION = "2022-06-28"
NOTION_BASE_URL = "https://api.notion.com/v1"

# Rate limiting
MAX_RETRIES = 5
BASE_BACKOFF_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 60.0


class NotionAPIError(Exception):
    """Error from Notion API."""

    def __init__(self, status_code: int, message: str, code: str | None = None) -> None:
        self.status_code = status_code
        self.message = message
        self.code = code
        super().__init__(f"Notion API error ({status_code}): {message}")


class NotionClient:
    """Client for Notion API using Nango OAuth tokens.

    Usage:
        client = NotionClient(nango_service, user_id)

        # Search for pages
        pages = await client.search("Project")

        # Get a specific page
        page = await client.get_page("page-id")

        # Get a database
        database = await client.get_database("database-id")
    """

    def __init__(
        self,
        nango_service: NangoService,
        connection_id: str,
    ) -> None:
        """Initialize the client.

        Args:
            nango_service: Nango service for OAuth
            connection_id: Connection ID (typically user_id) for Nango
        """
        self.nango = nango_service
        self.connection_id = connection_id
        self._access_token: str | None = None

    async def _get_token(self) -> str:
        """Get fresh access token from Nango."""
        token = await self.nango.get_fresh_access_token("notion", self.connection_id)
        if not token:
            raise NotionAPIError(401, "No valid Notion connection found")
        return token

    def _headers(self, token: str) -> dict[str, str]:
        """Build headers for Notion API requests."""
        return {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_API_VERSION,
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        endpoint: str,
        json_data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make a request to Notion API with retry and rate limiting.

        Args:
            method: HTTP method
            endpoint: API endpoint (without base URL)
            json_data: JSON body data
            params: Query parameters

        Returns:
            Response JSON data

        Raises:
            NotionAPIError: If request fails after retries
        """
        token = await self._get_token()
        url = f"{NOTION_BASE_URL}{endpoint}"

        for attempt in range(MAX_RETRIES):
            async with httpx.AsyncClient() as client:
                try:
                    response = await client.request(
                        method=method,
                        url=url,
                        headers=self._headers(token),
                        json=json_data,
                        params=params,
                        timeout=30.0,
                    )

                    # Handle rate limiting
                    if response.status_code == 429:
                        retry_after = float(response.headers.get("Retry-After", BASE_BACKOFF_SECONDS))
                        backoff = min(retry_after, MAX_BACKOFF_SECONDS)
                        print(f"[Notion] Rate limited, waiting {backoff}s", flush=True)
                        await asyncio.sleep(backoff)
                        continue

                    # Handle errors
                    if response.status_code >= 400:
                        try:
                            error_data = response.json()
                            message = error_data.get("message", "Unknown error")
                            code = error_data.get("code")
                        except Exception:
                            message = response.text
                            code = None
                        raise NotionAPIError(response.status_code, message, code)

                    return response.json()

                except httpx.TimeoutException:
                    if attempt < MAX_RETRIES - 1:
                        backoff = min(BASE_BACKOFF_SECONDS * (2 ** attempt), MAX_BACKOFF_SECONDS)
                        print(f"[Notion] Timeout, retrying in {backoff}s", flush=True)
                        await asyncio.sleep(backoff)
                    else:
                        raise NotionAPIError(408, "Request timeout after retries")

                except httpx.RequestError as e:
                    if attempt < MAX_RETRIES - 1:
                        backoff = min(BASE_BACKOFF_SECONDS * (2 ** attempt), MAX_BACKOFF_SECONDS)
                        print(f"[Notion] Request error: {e}, retrying in {backoff}s", flush=True)
                        await asyncio.sleep(backoff)
                    else:
                        raise NotionAPIError(500, f"Request failed: {e}")

        raise NotionAPIError(500, "Request failed after max retries")

    async def search(
        self,
        query: str = "",
        filter_type: str | None = None,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        """Search for pages and databases.

        Args:
            query: Search query (empty for all accessible content)
            filter_type: Filter by "page" or "database"
            page_size: Number of results per page

        Returns:
            List of search results
        """
        results = []
        start_cursor = None

        while True:
            body: dict[str, Any] = {"page_size": min(page_size, 100)}
            if query:
                body["query"] = query
            if filter_type:
                body["filter"] = {"value": filter_type, "property": "object"}
            if start_cursor:
                body["start_cursor"] = start_cursor

            response = await self._request("POST", "/search", json_data=body)
            results.extend(response.get("results", []))

            if not response.get("has_more"):
                break

            start_cursor = response.get("next_cursor")
            if not start_cursor:
                break

        return results

    async def get_page(self, page_id: str) -> NotionPage:
        """Get a page by ID.

        Args:
            page_id: Notion page ID

        Returns:
            NotionPage with metadata (blocks not fetched yet)
        """
        response = await self._request("GET", f"/pages/{page_id}")
        return self._parse_page(response)

    async def get_page_with_content(
        self,
        page_id: str,
        max_depth: int = 3,
    ) -> NotionPage:
        """Get a page with all its content blocks.

        Args:
            page_id: Notion page ID
            max_depth: Maximum depth for fetching nested blocks

        Returns:
            NotionPage with blocks populated
        """
        page = await self.get_page(page_id)
        page.blocks = await self.get_blocks(page_id, max_depth=max_depth)
        return page

    async def get_blocks(
        self,
        block_id: str,
        max_depth: int = 3,
        current_depth: int = 0,
    ) -> list[NotionBlock]:
        """Get all blocks for a page or block.

        Args:
            block_id: Page or block ID
            max_depth: Maximum depth for nested blocks
            current_depth: Current recursion depth

        Returns:
            List of blocks with children populated
        """
        blocks = []
        start_cursor = None

        while True:
            params = {"page_size": 100}
            if start_cursor:
                params["start_cursor"] = start_cursor

            response = await self._request("GET", f"/blocks/{block_id}/children", params=params)

            for block_data in response.get("results", []):
                block = self._parse_block(block_data)

                # Recursively fetch children if present and within depth limit
                if block.has_children and current_depth < max_depth:
                    block.children = await self.get_blocks(
                        block.id,
                        max_depth=max_depth,
                        current_depth=current_depth + 1,
                    )

                blocks.append(block)

            if not response.get("has_more"):
                break

            start_cursor = response.get("next_cursor")
            if not start_cursor:
                break

        return blocks

    async def get_database(self, database_id: str) -> NotionDatabase:
        """Get a database by ID (metadata only).

        Args:
            database_id: Notion database ID

        Returns:
            NotionDatabase with schema (entries not fetched yet)
        """
        response = await self._request("GET", f"/databases/{database_id}")
        return self._parse_database(response)

    async def get_database_with_entries(
        self,
        database_id: str,
        page_size: int = 100,
        fetch_content: bool = False,
    ) -> NotionDatabase:
        """Get a database with all its entries.

        Args:
            database_id: Notion database ID
            page_size: Number of entries per page
            fetch_content: Whether to fetch page content for each entry

        Returns:
            NotionDatabase with entries populated
        """
        database = await self.get_database(database_id)
        database.entries = await self.query_database(
            database_id,
            page_size=page_size,
            fetch_content=fetch_content,
        )
        return database

    async def query_database(
        self,
        database_id: str,
        filter_obj: dict[str, Any] | None = None,
        sorts: list[dict[str, Any]] | None = None,
        page_size: int = 100,
        fetch_content: bool = False,
    ) -> list[NotionPage]:
        """Query a database for entries.

        Args:
            database_id: Notion database ID
            filter_obj: Notion filter object
            sorts: Sort specification
            page_size: Number of entries per page
            fetch_content: Whether to fetch page content for each entry

        Returns:
            List of pages (database entries)
        """
        entries = []
        start_cursor = None

        while True:
            body: dict[str, Any] = {"page_size": min(page_size, 100)}
            if filter_obj:
                body["filter"] = filter_obj
            if sorts:
                body["sorts"] = sorts
            if start_cursor:
                body["start_cursor"] = start_cursor

            response = await self._request(
                "POST",
                f"/databases/{database_id}/query",
                json_data=body,
            )

            for page_data in response.get("results", []):
                page = self._parse_page(page_data)

                if fetch_content:
                    page.blocks = await self.get_blocks(page.id)

                entries.append(page)

            if not response.get("has_more"):
                break

            start_cursor = response.get("next_cursor")
            if not start_cursor:
                break

        return entries

    def _parse_page(self, data: dict[str, Any]) -> NotionPage:
        """Parse page data from API response."""
        # Extract title from properties
        title = "Untitled"
        properties = []

        for prop_name, prop_data in data.get("properties", {}).items():
            prop = self._parse_property(prop_name, prop_data)
            properties.append(prop)

            # Find title property
            if prop.type == "title":
                title = prop.get_display_value() or "Untitled"

        # Parse parent info
        parent = data.get("parent", {})
        parent_type = parent.get("type", "workspace")
        parent_id = None
        if parent_type == "page_id":
            parent_id = parent.get("page_id")
        elif parent_type == "database_id":
            parent_id = parent.get("database_id")

        return NotionPage(
            id=data["id"],
            title=title,
            url=data.get("url"),
            created_time=data.get("created_time"),
            last_edited_time=data.get("last_edited_time"),
            archived=data.get("archived", False),
            parent_type=parent_type,
            parent_id=parent_id,
            properties=properties,
            icon=data.get("icon"),
            cover=data.get("cover"),
        )

    def _parse_property(self, name: str, data: dict[str, Any]) -> NotionProperty:
        """Parse property data from API response."""
        prop_id = data.get("id", "")
        prop_type = data.get("type", "")

        # Extract value based on type
        value = data.get(prop_type)

        return NotionProperty(
            id=prop_id,
            type=prop_type,
            name=name,
            value=value,
        )

    def _parse_block(self, data: dict[str, Any]) -> NotionBlock:
        """Parse block data from API response."""
        block_type = data.get("type", "unsupported")

        # Store the entire block data as content
        content = {k: v for k, v in data.items() if k not in ["id", "type", "created_time", "last_edited_time", "has_children", "archived"]}

        return NotionBlock(
            id=data["id"],
            type=block_type,
            created_time=data.get("created_time"),
            last_edited_time=data.get("last_edited_time"),
            has_children=data.get("has_children", False),
            archived=data.get("archived", False),
            content=content,
        )

    def _parse_database(self, data: dict[str, Any]) -> NotionDatabase:
        """Parse database data from API response."""
        # Extract title
        title_data = data.get("title", [])
        title = " ".join(t.get("plain_text", "") for t in title_data) or "Untitled Database"

        return NotionDatabase(
            id=data["id"],
            title=title,
            url=data.get("url"),
            created_time=data.get("created_time"),
            last_edited_time=data.get("last_edited_time"),
            property_schema=data.get("properties", {}),
        )
