"""Notion data models for import functionality."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class NotionBlockType(str, Enum):
    """Types of Notion blocks we handle."""
    PARAGRAPH = "paragraph"
    HEADING_1 = "heading_1"
    HEADING_2 = "heading_2"
    HEADING_3 = "heading_3"
    BULLETED_LIST_ITEM = "bulleted_list_item"
    NUMBERED_LIST_ITEM = "numbered_list_item"
    TO_DO = "to_do"
    TOGGLE = "toggle"
    CODE = "code"
    QUOTE = "quote"
    CALLOUT = "callout"
    DIVIDER = "divider"
    TABLE = "table"
    TABLE_ROW = "table_row"
    IMAGE = "image"
    VIDEO = "video"
    FILE = "file"
    PDF = "pdf"
    BOOKMARK = "bookmark"
    EMBED = "embed"
    LINK_PREVIEW = "link_preview"
    SYNCED_BLOCK = "synced_block"
    TEMPLATE = "template"
    LINK_TO_PAGE = "link_to_page"
    CHILD_PAGE = "child_page"
    CHILD_DATABASE = "child_database"
    COLUMN = "column"
    COLUMN_LIST = "column_list"
    UNSUPPORTED = "unsupported"


class NotionRichText(BaseModel):
    """Rich text element from Notion."""
    plain_text: str
    href: str | None = None
    annotations: dict[str, Any] = Field(default_factory=dict)


class NotionBlock(BaseModel):
    """A block from a Notion page."""
    id: str
    type: str
    created_time: datetime | None = None
    last_edited_time: datetime | None = None
    has_children: bool = False
    archived: bool = False

    # Content varies by type - stored as raw dict
    content: dict[str, Any] = Field(default_factory=dict)

    # Children blocks (populated when has_children=True and fetched)
    children: list["NotionBlock"] = Field(default_factory=list)

    def get_text(self) -> str:
        """Extract plain text from this block."""
        block_type = self.type

        # Most text blocks have a rich_text array
        if block_type in self.content:
            block_data = self.content.get(block_type, {})
            rich_text = block_data.get("rich_text", [])
            text = " ".join(rt.get("plain_text", "") for rt in rich_text)

            # Handle special cases
            if block_type == "to_do":
                checked = block_data.get("checked", False)
                prefix = "[x]" if checked else "[ ]"
                text = f"{prefix} {text}"
            elif block_type.startswith("heading_"):
                level = block_type[-1]
                text = f"{'#' * int(level)} {text}"
            elif block_type == "code":
                language = block_data.get("language", "")
                text = f"```{language}\n{text}\n```"
            elif block_type == "quote":
                text = f"> {text}"

            return text

        # Handle other block types
        if block_type == "divider":
            return "---"
        if block_type == "child_page":
            return f"[Page: {self.content.get('child_page', {}).get('title', 'Untitled')}]"
        if block_type == "child_database":
            return f"[Database: {self.content.get('child_database', {}).get('title', 'Untitled')}]"
        if block_type in ("image", "video", "file", "pdf"):
            url = self.content.get(block_type, {}).get("url", "")
            return f"[{block_type}: {url}]" if url else f"[{block_type}]"
        if block_type == "bookmark":
            url = self.content.get("bookmark", {}).get("url", "")
            return f"[Bookmark: {url}]"

        return ""


class NotionProperty(BaseModel):
    """A property from a Notion page or database entry."""
    id: str
    type: str
    name: str
    value: Any = None

    def get_display_value(self) -> str:
        """Get human-readable value string."""
        if self.value is None:
            return ""

        prop_type = self.type

        if prop_type == "title":
            if isinstance(self.value, list):
                return " ".join(v.get("plain_text", "") for v in self.value)
            return str(self.value)

        if prop_type == "rich_text":
            if isinstance(self.value, list):
                return " ".join(v.get("plain_text", "") for v in self.value)
            return str(self.value)

        if prop_type == "number":
            return str(self.value) if self.value is not None else ""

        if prop_type == "select":
            return self.value.get("name", "") if isinstance(self.value, dict) else ""

        if prop_type == "multi_select":
            if isinstance(self.value, list):
                return ", ".join(v.get("name", "") for v in self.value)
            return ""

        if prop_type == "date":
            if isinstance(self.value, dict):
                start = self.value.get("start", "")
                end = self.value.get("end")
                if end:
                    return f"{start} - {end}"
                return start
            return ""

        if prop_type == "checkbox":
            return "Yes" if self.value else "No"

        if prop_type == "url":
            return str(self.value) if self.value else ""

        if prop_type == "email":
            return str(self.value) if self.value else ""

        if prop_type == "phone_number":
            return str(self.value) if self.value else ""

        if prop_type == "status":
            return self.value.get("name", "") if isinstance(self.value, dict) else ""

        if prop_type == "people":
            if isinstance(self.value, list):
                return ", ".join(v.get("name", "") for v in self.value)
            return ""

        if prop_type == "relation":
            if isinstance(self.value, list):
                return f"[{len(self.value)} relations]"
            return ""

        if prop_type == "formula":
            if isinstance(self.value, dict):
                formula_type = self.value.get("type")
                return str(self.value.get(formula_type, ""))
            return str(self.value)

        if prop_type == "rollup":
            if isinstance(self.value, dict):
                rollup_type = self.value.get("type")
                return str(self.value.get(rollup_type, ""))
            return str(self.value)

        # Default: try to convert to string
        return str(self.value) if self.value else ""


class NotionPage(BaseModel):
    """A Notion page with its content."""
    id: str
    title: str
    url: str | None = None
    created_time: datetime | None = None
    last_edited_time: datetime | None = None
    archived: bool = False

    # Parent info
    parent_type: str = "workspace"  # workspace, page_id, database_id
    parent_id: str | None = None

    # Hierarchy depth (for nested pages)
    depth: int = 0

    # Properties (for database entries)
    properties: list[NotionProperty] = Field(default_factory=list)

    # Content blocks
    blocks: list[NotionBlock] = Field(default_factory=list)

    # Icon and cover
    icon: dict[str, Any] | None = None
    cover: dict[str, Any] | None = None

    def get_full_text(self) -> str:
        """Get all text content from the page."""
        lines = [self.title]

        # Add properties if present
        for prop in self.properties:
            if prop.name.lower() != "name" and prop.name.lower() != "title":
                value = prop.get_display_value()
                if value:
                    lines.append(f"{prop.name}: {value}")

        # Add block content
        for block in self.blocks:
            text = block.get_text()
            if text:
                lines.append(text)
            # Handle children recursively
            for child in block.children:
                child_text = child.get_text()
                if child_text:
                    lines.append(f"  {child_text}")

        return "\n".join(lines)


class NotionDatabase(BaseModel):
    """A Notion database with its entries."""
    id: str
    title: str
    url: str | None = None
    created_time: datetime | None = None
    last_edited_time: datetime | None = None

    # Database schema (property definitions)
    property_schema: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # Database entries (pages)
    entries: list[NotionPage] = Field(default_factory=list)

    def get_property_names(self) -> list[str]:
        """Get list of property names in this database."""
        return list(self.property_schema.keys())


class NotionImportStatus(str, Enum):
    """Status of a Notion import job."""
    PENDING = "pending"
    STARTED = "started"
    FETCHING = "fetching"
    PROCESSING = "processing"
    COMPLETE = "complete"
    FAILED = "failed"


class NotionImportJob(BaseModel):
    """Tracks the progress of a Notion import."""
    import_id: str
    org_id: str
    user_id: str
    status: NotionImportStatus = NotionImportStatus.PENDING
    created_at: datetime
    updated_at: datetime | None = None
    completed_at: datetime | None = None

    # Configuration
    root_page_ids: list[str] | None = None
    include_databases: bool = True
    include_comments: bool = False
    recursive: bool = True

    # Progress tracking
    pages_found: int = 0
    pages_processed: int = 0
    databases_found: int = 0
    databases_processed: int = 0
    recordings_created: int = 0

    # Results
    recording_ids: list[str] = Field(default_factory=list)
    error: str | None = None


class NotionImportRequest(BaseModel):
    """Request to start a Notion import."""
    root_page_ids: list[str] | None = None
    include_databases: bool = True
    include_comments: bool = False
    recursive: bool = True


class NotionImportResponse(BaseModel):
    """Response from a Notion import operation."""
    import_id: str
    status: NotionImportStatus
    pages_found: int
    pages_processed: int
    databases_found: int = 0
    databases_processed: int = 0
    recordings_created: int = 0
    error: str | None = None
