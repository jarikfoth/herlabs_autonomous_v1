"""Dependency injection container for the Autonomous Codebase Engine."""

from typing import Optional

from src.config import get_settings, Settings
from src.models.database import SupabaseClient

# Global service instances
_supabase_client: Optional[SupabaseClient] = None
_embedding_service: Optional["EmbeddingService"] = None
_extraction_service: Optional["ExtractionService"] = None
_suggestion_service: Optional["SuggestionService"] = None
_worktree_service: Optional["WorktreeService"] = None
_execution_service: Optional["ExecutionService"] = None
_indexer_service: Optional["IndexerService"] = None
_markdown_service: Optional["MarkdownService"] = None
_ide_integration_service: Optional["IDEIntegrationService"] = None
_engine: Optional["Engine"] = None
_transcription_service: Optional["TranscriptionService"] = None
_gardener: Optional["KnowledgeGardener"] = None


async def init_services() -> None:
    """Initialize all services on application startup."""
    global _supabase_client, _embedding_service, _extraction_service
    global _suggestion_service, _worktree_service, _execution_service
    global _indexer_service, _markdown_service, _engine, _transcription_service
    global _gardener

    settings = get_settings()

    # Initialize Supabase client
    _supabase_client = SupabaseClient(settings)
    await _supabase_client.connect()
    print("[Dependencies] Supabase client initialized", flush=True)

    # Initialize services (import here to avoid circular imports)
    from src.services.embeddings import EmbeddingService
    from src.services.extraction import ExtractionService
    from src.services.suggestion import SuggestionService
    from src.services.worktree import WorktreeService
    from src.services.execution import ExecutionService
    from src.services.indexer import IndexerService
    from src.services.markdown import MarkdownService
    from src.services.engine import Engine
    from src.services.transcription import TranscriptionService
    from src.services.gardener import KnowledgeGardener
    from src.services.ide_integration import IDEIntegrationService

    _embedding_service = EmbeddingService(settings)
    print("[Dependencies] Embedding service initialized", flush=True)

    _extraction_service = ExtractionService(settings)
    print("[Dependencies] Extraction service initialized", flush=True)

    _indexer_service = IndexerService(settings)
    print("[Dependencies] Indexer service initialized", flush=True)

    _worktree_service = WorktreeService(settings)
    print("[Dependencies] Worktree service initialized", flush=True)

    _markdown_service = MarkdownService()
    print("[Dependencies] Markdown service initialized", flush=True)

    _ide_integration_service = IDEIntegrationService()
    print("[Dependencies] IDE Integration service initialized", flush=True)

    _gardener = KnowledgeGardener(
        settings=settings,
        db=_supabase_client,
    )
    print("[Dependencies] Knowledge Gardener initialized", flush=True)

    _suggestion_service = SuggestionService(
        settings=settings,
        db=_supabase_client,
        extraction_service=_extraction_service,
        embedding_service=_embedding_service,
        indexer_service=_indexer_service,
    )
    print("[Dependencies] Suggestion service initialized", flush=True)

    _execution_service = ExecutionService(
        settings=settings,
        db=_supabase_client,
        worktree_service=_worktree_service,
        markdown_service=_markdown_service,
    )
    print("[Dependencies] Execution service initialized", flush=True)

    _engine = Engine(
        db=_supabase_client,
        extraction_service=_extraction_service,
        suggestion_service=_suggestion_service,
        embedding_service=_embedding_service,
        gardener=_gardener,
    )
    print("[Dependencies] Engine initialized", flush=True)

    _transcription_service = TranscriptionService(settings)
    print("[Dependencies] Transcription service initialized", flush=True)

    print("[Dependencies] All services initialized successfully", flush=True)


async def shutdown_services() -> None:
    """Shutdown all services on application shutdown."""
    global _supabase_client, _transcription_service

    if _transcription_service:
        await _transcription_service.shutdown()
        print("[Dependencies] Transcription service shutdown", flush=True)

    print("[Dependencies] All services shutdown", flush=True)


def get_db() -> SupabaseClient:
    """Get the Supabase client."""
    if _supabase_client is None:
        raise RuntimeError("Services not initialized")
    return _supabase_client


def get_embedding_service() -> "EmbeddingService":
    """Get the embedding service."""
    if _embedding_service is None:
        raise RuntimeError("Services not initialized")
    return _embedding_service


def get_extraction_service() -> "ExtractionService":
    """Get the extraction service."""
    if _extraction_service is None:
        raise RuntimeError("Services not initialized")
    return _extraction_service


def get_suggestion_service() -> "SuggestionService":
    """Get the suggestion service."""
    if _suggestion_service is None:
        raise RuntimeError("Services not initialized")
    return _suggestion_service


def get_worktree_service() -> "WorktreeService":
    """Get the worktree service."""
    if _worktree_service is None:
        raise RuntimeError("Services not initialized")
    return _worktree_service


def get_execution_service() -> "ExecutionService":
    """Get the execution service."""
    if _execution_service is None:
        raise RuntimeError("Services not initialized")
    return _execution_service


def get_indexer_service() -> "IndexerService":
    """Get the indexer service."""
    if _indexer_service is None:
        raise RuntimeError("Services not initialized")
    return _indexer_service


def get_markdown_service() -> "MarkdownService":
    """Get the markdown service."""
    if _markdown_service is None:
        raise RuntimeError("Services not initialized")
    return _markdown_service


def get_engine() -> "Engine":
    """Get the engine."""
    if _engine is None:
        raise RuntimeError("Services not initialized")
    return _engine


def get_transcription_service() -> "TranscriptionService":
    """Get the transcription service."""
    if _transcription_service is None:
        raise RuntimeError("Services not initialized")
    return _transcription_service


def get_gardener() -> "KnowledgeGardener":
    """Get the Knowledge Gardener."""
    if _gardener is None:
        raise RuntimeError("Services not initialized")
    return _gardener


def get_ide_integration_service() -> "IDEIntegrationService":
    """Get the IDE Integration service."""
    if _ide_integration_service is None:
        raise RuntimeError("Services not initialized")
    return _ide_integration_service
