"""Main FastAPI application for the Autonomous Codebase Engine."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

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
        title="Autonomous Codebase Engine",
        description="AI system that listens to dev meetings and autonomously prototypes code changes",
        version="0.1.0",
        lifespan=lifespan,
    )

    # CORS middleware - allow all origins for local development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Import and include routers
    from src.api import auth, brain, projects, chunks, suggestions, executions, transcripts, websocket, meetings

    app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
    app.include_router(brain.router, prefix="/api/brain", tags=["brain"])
    app.include_router(projects.router, prefix="/api/projects", tags=["projects"])
    app.include_router(chunks.router, prefix="/api/chunks", tags=["chunks"])
    app.include_router(suggestions.router, prefix="/api/suggestions", tags=["suggestions"])
    app.include_router(executions.router, prefix="/api/executions", tags=["executions"])
    app.include_router(transcripts.router, prefix="/api/transcripts", tags=["transcripts"])
    app.include_router(websocket.router, prefix="/ws", tags=["websocket"])
    app.include_router(meetings.router, prefix="/api/meetings", tags=["meetings"])

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        """Basic health check endpoint."""
        return {"status": "healthy"}

    @app.get("/health/detailed")
    async def detailed_health_check() -> dict[str, str]:
        """Detailed health check with service status."""
        from src.dependencies import get_db
        try:
            db = get_db()
            # Test database connection
            await db.list_orgs()
            return {"status": "healthy", "database": "connected"}
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    # Serve web UI
    web_dir = Path(__file__).parent.parent / "web"
    if web_dir.exists():
        @app.get("/")
        async def serve_ui():
            """Serve the web UI."""
            return FileResponse(web_dir / "index.html")

        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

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
