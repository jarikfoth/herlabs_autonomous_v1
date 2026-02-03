"""Dependency injection container for services."""

from typing import TYPE_CHECKING

from src.config import get_settings

if TYPE_CHECKING:
    from src.services.chat import ChatService
    from src.services.embeddings import EmbeddingService
    from src.services.engine import Engine
    from src.services.extraction import ExtractionService
    from src.services.knowledge_graph import KnowledgeGraphService
    from src.services.retrieval import RetrievalService
    from src.services.gardener import KnowledgeGardener
    from src.services.transcription import TranscriptionService
    from src.services.topic_service import TopicService
    from src.services.news_feed_service import NewsFeedService
    from src.services.health import ConnectionHealthMonitor
    from src.services.agentability import AgentabilityService
    from src.services.task_executor import TaskExecutorService
    from src.services.nango_service import NangoService
    from src.services.notion_import import NotionImportService

# Global service instances
_transcription_service: "TranscriptionService | None" = None
_extraction_service: "ExtractionService | None" = None
_knowledge_graph_service: "KnowledgeGraphService | None" = None
_embedding_service: "EmbeddingService | None" = None
_retrieval_service: "RetrievalService | None" = None
_chat_service: "ChatService | None" = None
_topic_service: "TopicService | None" = None
_news_feed_service: "NewsFeedService | None" = None
_gardener_service: "KnowledgeGardener | None" = None
_health_monitor: "ConnectionHealthMonitor | None" = None
_agentability_service: "AgentabilityService | None" = None
_task_executor_service: "TaskExecutorService | None" = None
_nango_service: "NangoService | None" = None
_notion_import_service: "NotionImportService | None" = None
_engine_service: "Engine | None" = None


async def init_services() -> None:
    """Initialize all services on application startup."""
    global _transcription_service, _extraction_service, _knowledge_graph_service
    global _embedding_service, _retrieval_service, _chat_service
    global _topic_service, _news_feed_service, _gardener_service, _health_monitor
    global _agentability_service, _task_executor_service
    global _nango_service, _notion_import_service, _engine_service

    from src.services.chat import ChatService
    from src.services.embeddings import EmbeddingService
    from src.services.engine import Engine
    from src.services.extraction import ExtractionService
    from src.services.knowledge_graph import KnowledgeGraphService
    from src.services.retrieval import RetrievalService
    from src.services.gardener import KnowledgeGardener
    from src.services.transcription import TranscriptionService
    from src.services.topic_service import TopicService
    from src.services.news_feed_service import NewsFeedService
    from src.services.health import ConnectionHealthMonitor
    from src.services.agentability import AgentabilityService
    from src.services.task_executor import TaskExecutorService
    from src.services.nango_service import NangoService
    from src.services.notion_import import NotionImportService

    settings = get_settings()

    # Initialize services
    _transcription_service = TranscriptionService(settings)
    _knowledge_graph_service = KnowledgeGraphService(settings)
    _embedding_service = EmbeddingService(settings)
    _topic_service = TopicService(settings, _embedding_service)
    _news_feed_service = NewsFeedService(settings)

    # Gardener gets graph access (Phase 1)
    _gardener_service = KnowledgeGardener(settings, _knowledge_graph_service)

    _extraction_service = ExtractionService(
        settings, _knowledge_graph_service, _embedding_service, _topic_service, _news_feed_service, _gardener_service
    )

    # Retrieval gets gardener access for company context (Phase 4)
    _retrieval_service = RetrievalService(settings, _knowledge_graph_service, _embedding_service, _gardener_service)
    _chat_service = ChatService(settings, _retrieval_service, _gardener_service)

    # Agentability and task execution services
    _agentability_service = AgentabilityService(settings, _gardener_service, _retrieval_service)
    _task_executor_service = TaskExecutorService(settings, _retrieval_service, _gardener_service)

    # Nango and Notion import services (optional - only if configured)
    _nango_service = NangoService(settings)
    _notion_import_service = NotionImportService(
        settings,
        _nango_service,
        _embedding_service.supabase,  # Pass supabase client
        _extraction_service,
        _gardener_service,
    )

    # Engine service (unified chunk processing)
    _engine_service = Engine(settings, _knowledge_graph_service, _embedding_service)
    _engine_service.set_extraction_service(_extraction_service)
    _engine_service.set_gardener_service(_gardener_service)

    # Connect to databases and initialize schemas
    await _knowledge_graph_service.connect()
    await _knowledge_graph_service.init_schema()
    await _embedding_service.connect()
    await _topic_service.connect()
    await _news_feed_service.connect()
    await _gardener_service.connect()
    await _engine_service.connect()

    # Initialize health monitor for long recording sessions
    _health_monitor = ConnectionHealthMonitor()

    async def check_supabase() -> None:
        """Health check for Supabase."""
        if _embedding_service:
            await _embedding_service.supabase.client.table("recordings").select("id").limit(1).execute()

    async def check_neo4j() -> None:
        """Health check for Neo4j."""
        if _knowledge_graph_service:
            await _knowledge_graph_service.health_check()

    async def reconnect_neo4j() -> None:
        """Reconnect Neo4j."""
        if _knowledge_graph_service:
            await _knowledge_graph_service.close()
            await _knowledge_graph_service.connect()

    _health_monitor.configure(
        supabase_check=check_supabase,
        neo4j_check=check_neo4j,
        neo4j_reconnect=reconnect_neo4j,
    )
    await _health_monitor.start()


async def shutdown_services() -> None:
    """Cleanup services on application shutdown."""
    global _knowledge_graph_service, _health_monitor

    # Stop health monitor first
    if _health_monitor:
        await _health_monitor.stop()

    if _knowledge_graph_service:
        await _knowledge_graph_service.close()


def get_transcription_service() -> "TranscriptionService":
    """Get transcription service instance."""
    if _transcription_service is None:
        raise RuntimeError("Services not initialized")
    return _transcription_service


def get_extraction_service() -> "ExtractionService":
    """Get extraction service instance."""
    if _extraction_service is None:
        raise RuntimeError("Services not initialized")
    return _extraction_service


def get_knowledge_graph_service() -> "KnowledgeGraphService":
    """Get knowledge graph service instance."""
    if _knowledge_graph_service is None:
        raise RuntimeError("Services not initialized")
    return _knowledge_graph_service


def get_embedding_service() -> "EmbeddingService":
    """Get embedding service instance."""
    if _embedding_service is None:
        raise RuntimeError("Services not initialized")
    return _embedding_service


def get_retrieval_service() -> "RetrievalService":
    """Get retrieval service instance."""
    if _retrieval_service is None:
        raise RuntimeError("Services not initialized")
    return _retrieval_service


def get_chat_service() -> "ChatService":
    """Get chat service instance."""
    if _chat_service is None:
        raise RuntimeError("Services not initialized")
    return _chat_service


def get_topic_service() -> "TopicService":
    """Get topic service instance."""
    if _topic_service is None:
        raise RuntimeError("Services not initialized")
    return _topic_service


def get_news_feed_service() -> "NewsFeedService":
    """Get news feed service instance."""
    if _news_feed_service is None:
        raise RuntimeError("Services not initialized")
    return _news_feed_service


def get_health_monitor() -> "ConnectionHealthMonitor":
    """Get health monitor instance."""
    if _health_monitor is None:
        raise RuntimeError("Services not initialized")
    return _health_monitor


def get_gardener_service() -> "KnowledgeGardener":
    """Get knowledge gardener service instance."""
    if _gardener_service is None:
        raise RuntimeError("Services not initialized")
    return _gardener_service


def get_agentability_service() -> "AgentabilityService":
    """Get agentability service instance."""
    if _agentability_service is None:
        raise RuntimeError("Services not initialized")
    return _agentability_service


def get_task_executor_service() -> "TaskExecutorService":
    """Get task executor service instance."""
    if _task_executor_service is None:
        raise RuntimeError("Services not initialized")
    return _task_executor_service


def get_nango_service() -> "NangoService":
    """Get Nango service instance."""
    if _nango_service is None:
        raise RuntimeError("Services not initialized")
    return _nango_service


def get_notion_import_service() -> "NotionImportService":
    """Get Notion import service instance."""
    if _notion_import_service is None:
        raise RuntimeError("Services not initialized")
    return _notion_import_service


def get_engine_service() -> "Engine":
    """Get engine service instance."""
    if _engine_service is None:
        raise RuntimeError("Services not initialized")
    return _engine_service


# Backward compatibility alias
def get_synthesis_service() -> "KnowledgeGardener":
    """Get gardener service (backward-compatible alias for synthesis service)."""
    return get_gardener_service()
