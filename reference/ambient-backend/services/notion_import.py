"""Notion import service for importing content into the Brain.

This service orchestrates the import of Notion pages and databases,
converting them to recordings with source_type="import_structured".
"""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from src.config import Settings
from src.models.notion import (
    NotionBlock,
    NotionDatabase,
    NotionImportJob,
    NotionImportStatus,
    NotionPage,
)
from src.services.nango_service import NangoService
from src.services.notion_client import NotionClient


class TranscriptSegment:
    """A segment of transcript-like content from Notion."""

    def __init__(
        self,
        segment_number: int,
        text: str,
        source: str = "notion_import",
    ) -> None:
        self.id = str(uuid4())
        self.segment_number = segment_number
        self.text = text
        self.start_time = 0.0  # No temporal data for imports
        self.end_time = 0.0
        self.source = source
        self.speaker_id = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for database insertion."""
        return {
            "id": self.id,
            "segment_number": self.segment_number,
            "text": self.text,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "speaker_id": self.speaker_id,
        }


class NotionPageConverter:
    """Converts Notion pages to Ambient recordings."""

    def __init__(self, org_id: str) -> None:
        self.org_id = org_id

    def convert_page(
        self,
        page: NotionPage,
    ) -> tuple[dict[str, Any], list[TranscriptSegment]]:
        """Convert a Notion page to a recording with segments.

        Args:
            page: The Notion page to convert

        Returns:
            Tuple of (recording_dict, segments)
        """
        # Create recording with structured source type
        recording = {
            "id": str(uuid4()),
            "org_id": self.org_id,
            "user_id": "00000000-0000-0000-0000-000000000000",  # System user
            "origin": f"Notion: {page.title}",
            "status": "processing",
            "source_type": "import_structured",
            "source_characteristics": {
                "notion_page_id": page.id,
                "notion_url": page.url,
                "has_database_properties": bool(page.properties),
                "block_count": len(page.blocks),
                "is_database_entry": page.parent_type == "database_id",
                "hierarchy_depth": page.depth,
                "parent_type": page.parent_type,
                "parent_id": page.parent_id,
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        # Flatten blocks to segments
        segments = self._blocks_to_segments(page)

        return recording, segments

    def _blocks_to_segments(self, page: NotionPage) -> list[TranscriptSegment]:
        """Flatten page content to linear segments.

        Args:
            page: The Notion page

        Returns:
            List of transcript segments
        """
        segments = []
        segment_number = 0

        # Add title as first segment
        if page.title:
            segments.append(TranscriptSegment(
                segment_number=segment_number,
                text=f"# {page.title}",
            ))
            segment_number += 1

        # Add properties summary if present
        property_lines = []
        for prop in page.properties:
            if prop.name.lower() not in ("name", "title"):
                value = prop.get_display_value()
                if value:
                    property_lines.append(f"{prop.name}: {value}")

        if property_lines:
            segments.append(TranscriptSegment(
                segment_number=segment_number,
                text="[Properties] " + " | ".join(property_lines),
            ))
            segment_number += 1

        # Add blocks recursively
        segment_number = self._process_blocks(
            page.blocks,
            segments,
            segment_number,
            indent_level=0,
        )

        return segments

    def _process_blocks(
        self,
        blocks: list[NotionBlock],
        segments: list[TranscriptSegment],
        segment_number: int,
        indent_level: int = 0,
    ) -> int:
        """Recursively process blocks into segments.

        Args:
            blocks: List of blocks to process
            segments: List to append segments to
            segment_number: Current segment number
            indent_level: Current indentation level

        Returns:
            Next segment number
        """
        indent = "  " * indent_level

        for block in blocks:
            text = block.get_text()
            if text and text.strip():
                # Add indentation for nested content
                if indent_level > 0:
                    text = f"{indent}{text}"

                segments.append(TranscriptSegment(
                    segment_number=segment_number,
                    text=text,
                ))
                segment_number += 1

            # Process children
            if block.children:
                segment_number = self._process_blocks(
                    block.children,
                    segments,
                    segment_number,
                    indent_level=indent_level + 1,
                )

        return segment_number

    def convert_database(
        self,
        database: NotionDatabase,
    ) -> list[tuple[dict[str, Any], list[TranscriptSegment]]]:
        """Convert a Notion database to multiple recordings.

        Each database entry becomes a mini-recording with structured properties.

        Args:
            database: The Notion database with entries

        Returns:
            List of (recording_dict, segments) tuples
        """
        results = []

        for entry in database.entries:
            # Structured properties become explicit facts
            property_text = self._properties_to_text(entry.properties)

            # Create recording for this entry
            recording = {
                "id": str(uuid4()),
                "org_id": self.org_id,
                "user_id": "00000000-0000-0000-0000-000000000000",
                "origin": f"Notion DB: {database.title} - {entry.title}",
                "status": "processing",
                "source_type": "import_structured",
                "source_characteristics": {
                    "notion_page_id": entry.id,
                    "notion_url": entry.url,
                    "is_database_entry": True,
                    "database_id": database.id,
                    "database_name": database.title,
                    "has_database_properties": True,
                    "property_names": [p.name for p in entry.properties],
                },
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

            # Build segments
            segments = []
            segment_number = 0

            # Title segment
            segments.append(TranscriptSegment(
                segment_number=segment_number,
                text=f"# {entry.title} (from {database.title})",
            ))
            segment_number += 1

            # Properties segment
            if property_text:
                segments.append(TranscriptSegment(
                    segment_number=segment_number,
                    text=f"[Properties] {property_text}",
                ))
                segment_number += 1

            # Content segments from blocks
            segment_number = self._process_blocks(
                entry.blocks,
                segments,
                segment_number,
            )

            results.append((recording, segments))

        return results

    def _properties_to_text(self, properties: list) -> str:
        """Convert properties to a text summary.

        Args:
            properties: List of NotionProperty objects

        Returns:
            Text representation of properties
        """
        parts = []
        for prop in properties:
            if prop.name.lower() not in ("name", "title"):
                value = prop.get_display_value()
                if value:
                    parts.append(f"{prop.name}: {value}")
        return " | ".join(parts)


class NotionImportService:
    """Service for importing Notion content into the Brain.

    Usage:
        service = NotionImportService(settings, nango_service, supabase, extraction_service)

        # Start an import
        job = await service.start_import(
            org_id="...",
            user_id="...",
            root_page_ids=["page-id-1", "page-id-2"],
        )

        # Check status
        job = await service.get_import_status(job.import_id)
    """

    def __init__(
        self,
        settings: Settings,
        nango_service: NangoService,
        supabase: Any,  # SupabaseClient
        extraction_service: Any | None = None,  # ExtractionService
        gardener_service: Any | None = None,  # KnowledgeGardener
    ) -> None:
        self.settings = settings
        self.nango = nango_service
        self.supabase = supabase
        self.extraction_service = extraction_service
        self.gardener_service = gardener_service

        # In-memory job tracking (production would use database)
        self._jobs: dict[str, NotionImportJob] = {}

    async def start_import(
        self,
        org_id: str,
        user_id: str,
        root_page_ids: list[str] | None = None,
        include_databases: bool = True,
        include_comments: bool = False,
        recursive: bool = True,
    ) -> NotionImportJob:
        """Start a Notion import job.

        Args:
            org_id: Organization ID
            user_id: User ID (also used as Nango connection ID)
            root_page_ids: Specific page IDs to import (None for all accessible)
            include_databases: Whether to import database entries
            include_comments: Whether to import comments
            recursive: Whether to recursively import nested pages

        Returns:
            Import job with status
        """
        now = datetime.now(timezone.utc)

        job = NotionImportJob(
            import_id=str(uuid4()),
            org_id=org_id,
            user_id=user_id,
            status=NotionImportStatus.STARTED,
            created_at=now,
            updated_at=now,
            root_page_ids=root_page_ids,
            include_databases=include_databases,
            include_comments=include_comments,
            recursive=recursive,
        )

        self._jobs[job.import_id] = job

        # Run import in background (in production, use task queue)
        try:
            await self._run_import(job)
        except Exception as e:
            job.status = NotionImportStatus.FAILED
            job.error = str(e)
            print(f"[NotionImport] Import failed: {e}", flush=True)

        return job

    async def get_import_status(self, import_id: str) -> NotionImportJob | None:
        """Get the status of an import job.

        Args:
            import_id: Import job ID

        Returns:
            Import job or None if not found
        """
        return self._jobs.get(import_id)

    async def _run_import(self, job: NotionImportJob) -> None:
        """Run the import process.

        Args:
            job: Import job to execute
        """
        print(f"[NotionImport] Starting import {job.import_id}", flush=True)

        # Create Notion client
        client = NotionClient(self.nango, job.user_id)
        converter = NotionPageConverter(job.org_id)

        job.status = NotionImportStatus.FETCHING
        job.updated_at = datetime.now(timezone.utc)

        # Fetch content from Notion
        if job.root_page_ids:
            # Import specific pages
            pages = []
            databases = []
            for page_id in job.root_page_ids:
                try:
                    page = await client.get_page_with_content(page_id)
                    pages.append(page)
                except Exception as e:
                    print(f"[NotionImport] Error fetching page {page_id}: {e}", flush=True)
        else:
            # Search for all accessible content
            search_results = await client.search()
            pages = []
            databases = []

            for result in search_results:
                if result.get("object") == "page":
                    try:
                        page = await client.get_page_with_content(result["id"])
                        pages.append(page)
                    except Exception as e:
                        print(f"[NotionImport] Error fetching page: {e}", flush=True)
                elif result.get("object") == "database" and job.include_databases:
                    try:
                        db = await client.get_database_with_entries(
                            result["id"],
                            fetch_content=True,
                        )
                        databases.append(db)
                    except Exception as e:
                        print(f"[NotionImport] Error fetching database: {e}", flush=True)

        job.pages_found = len(pages)
        job.databases_found = len(databases)
        print(f"[NotionImport] Found {len(pages)} pages, {len(databases)} databases", flush=True)

        job.status = NotionImportStatus.PROCESSING
        job.updated_at = datetime.now(timezone.utc)

        # Process pages
        for page in pages:
            try:
                recording_id = await self._process_page(converter, page)
                if recording_id:
                    job.recording_ids.append(recording_id)
                    job.recordings_created += 1
                job.pages_processed += 1
                job.updated_at = datetime.now(timezone.utc)
            except Exception as e:
                print(f"[NotionImport] Error processing page {page.id}: {e}", flush=True)

        # Process databases
        for database in databases:
            try:
                recording_ids = await self._process_database(converter, database)
                job.recording_ids.extend(recording_ids)
                job.recordings_created += len(recording_ids)
                job.databases_processed += 1
                job.updated_at = datetime.now(timezone.utc)
            except Exception as e:
                print(f"[NotionImport] Error processing database {database.id}: {e}", flush=True)

        job.status = NotionImportStatus.COMPLETE
        job.completed_at = datetime.now(timezone.utc)
        job.updated_at = job.completed_at

        print(f"[NotionImport] Import complete: {job.recordings_created} recordings created", flush=True)

    async def _process_page(
        self,
        converter: NotionPageConverter,
        page: NotionPage,
    ) -> str | None:
        """Process a single page into a recording.

        Args:
            converter: Page converter
            page: Notion page to process

        Returns:
            Recording ID if successful, None otherwise
        """
        # Convert page to recording format
        recording, segments = converter.convert_page(page)

        if not segments:
            print(f"[NotionImport] Skipping empty page: {page.title}", flush=True)
            return None

        # Insert recording into database
        await self.supabase.client.table("recordings").insert(recording).execute()

        # Insert transcript segments
        for segment in segments:
            segment_data = segment.to_dict()
            segment_data["recording_id"] = recording["id"]
            await self.supabase.client.table("transcript_segments").insert(segment_data).execute()

        print(f"[NotionImport] Created recording for page: {page.title}", flush=True)

        # Run extraction pipeline if available
        if self.extraction_service:
            try:
                segment_dicts = [s.to_dict() for s in segments]
                await self.extraction_service.extract_from_transcript(
                    recording_id=recording["id"],
                    segments=segment_dicts,
                    source_type="import_structured",
                    source_characteristics=recording["source_characteristics"],
                )
            except Exception as e:
                print(f"[NotionImport] Extraction error for {page.title}: {e}", flush=True)

        return recording["id"]

    async def _process_database(
        self,
        converter: NotionPageConverter,
        database: NotionDatabase,
    ) -> list[str]:
        """Process a database into multiple recordings.

        Args:
            converter: Page converter
            database: Notion database to process

        Returns:
            List of recording IDs created
        """
        recording_ids = []

        # Convert database entries to recordings
        entries = converter.convert_database(database)

        for recording, segments in entries:
            if not segments:
                continue

            # Insert recording
            await self.supabase.client.table("recordings").insert(recording).execute()

            # Insert segments
            for segment in segments:
                segment_data = segment.to_dict()
                segment_data["recording_id"] = recording["id"]
                await self.supabase.client.table("transcript_segments").insert(segment_data).execute()

            recording_ids.append(recording["id"])

            # Run extraction if available
            if self.extraction_service:
                try:
                    segment_dicts = [s.to_dict() for s in segments]
                    await self.extraction_service.extract_from_transcript(
                        recording_id=recording["id"],
                        segments=segment_dicts,
                        source_type="import_structured",
                        source_characteristics=recording["source_characteristics"],
                    )
                except Exception as e:
                    print(f"[NotionImport] Extraction error for db entry: {e}", flush=True)

        print(f"[NotionImport] Created {len(recording_ids)} recordings from database: {database.title}", flush=True)
        return recording_ids
