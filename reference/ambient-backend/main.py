from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api import auth, brain, chat, chunks, dashboard, feedback, integrations, news_feed, notion_import, recordings, search, tasks, topics, websocket
from src.config import get_settings
from src.dependencies import init_services, shutdown_services


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan manager - init and cleanup services."""
    await init_services()
    yield
    await shutdown_services()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="Ambient API",
        description="Backend API for Ambient - Company Brain AI Platform",
        version="0.1.0",
        lifespan=lifespan,
    )

    # CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_url, "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Include routers
    app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
    app.include_router(recordings.router, prefix="/api/recordings", tags=["recordings"])
    app.include_router(chat.router, prefix="/api/chat", tags=["chat"])
    app.include_router(search.router, prefix="/api/search", tags=["search"])
    app.include_router(topics.router, prefix="/api/topics", tags=["topics"])
    app.include_router(news_feed.router, prefix="/api/news-feed", tags=["news-feed"])
    app.include_router(feedback.router, prefix="/api/feedback", tags=["feedback"])
    app.include_router(dashboard.router, prefix="/api/dashboard", tags=["dashboard"])
    app.include_router(brain.router, prefix="/api/brain", tags=["brain"])
    app.include_router(tasks.router, prefix="/api/tasks", tags=["tasks"])
    app.include_router(integrations.router, prefix="/api/integrations", tags=["integrations"])
    app.include_router(notion_import.router, prefix="/api/brain/import", tags=["import"])
    app.include_router(websocket.router, prefix="/ws", tags=["websocket"])
    app.include_router(chunks.router, prefix="/api/chunks", tags=["chunks"])

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        """Basic health check endpoint."""
        return {"status": "healthy"}

    @app.get("/health/detailed")
    async def detailed_health_check():
        """Detailed health check with connection status."""
        try:
            from src.dependencies import get_health_monitor
            health_monitor = get_health_monitor()
            return await health_monitor.check_now()
        except Exception as e:
            return {
                "overall": "unknown",
                "error": str(e),
                "monitoring_active": False,
            }

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "src.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.debug,
    )
