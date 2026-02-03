# Ambient Backend

Backend API for Ambient - Company Brain AI Platform.

## Tech Stack

- **Framework**: FastAPI (Python 3.11+)
- **Package Manager**: uv
- **Transcription**: Deepgram streaming API
- **Knowledge Graph**: Neo4j Aura
- **Vector Store**: Supabase pgvector
- **Embeddings**: OpenAI text-embedding-3-small
- **LLM**: Claude (Haiku for extraction/rerank, Opus 4.5 for chat)

## Quick Start

### Prerequisites

- Python 3.11+
- uv package manager
- Docker (for local Neo4j)
- Supabase account
- Neo4j Aura account
- API keys: Deepgram, OpenAI, Anthropic

### Setup

1. **Install dependencies**
   ```bash
   cd backend
   uv sync
   ```

2. **Configure environment**
   ```bash
   cp .env.example .env
   # Edit .env with your API keys
   ```

3. **Set up Supabase**
   - Create a new Supabase project
   - Run the migration in `supabase/migrations/001_initial_schema.sql`
   - Copy your project URL and keys to `.env`

4. **Set up Neo4j Aura**
   - Create a free Neo4j Aura instance
   - Copy the connection URI and credentials to `.env`

5. **Run locally**
   ```bash
   # Start Neo4j (optional, if using local instead of Aura)
   docker-compose up -d neo4j

   # Run the API
   uv run uvicorn src.main:app --reload
   ```

6. **Verify**
   - API docs: http://localhost:8000/docs
   - Health check: http://localhost:8000/health

## API Endpoints

### Recordings

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/recordings` | Start a new recording |
| PATCH | `/api/recordings/{id}` | Update recording (mark complete) |
| GET | `/api/recordings` | List recordings |
| GET | `/api/recordings/by-day` | Get recordings grouped by day |
| GET | `/api/recordings/{id}` | Get single recording with details |
| DELETE | `/api/recordings/{id}` | Delete a recording |

### Chat

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/chat` | Send message, get response |
| POST | `/api/chat/stream` | Stream chat response (SSE) |
| GET | `/api/chat/conversations` | List conversations |
| GET | `/api/chat/conversations/{id}` | Get conversation history |

### Search

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/search?q=...` | Search across recordings/insights |

### WebSocket

| Endpoint | Description |
|----------|-------------|
| `/ws/transcribe/{recording_id}` | Real-time audio transcription |
| `/ws/test` | Test WebSocket connection |

## Architecture

```
src/
├── main.py              # FastAPI app
├── config.py            # Settings
├── dependencies.py      # DI container
├── api/                 # API routers
│   ├── recordings.py
│   ├── chat.py
│   ├── search.py
│   └── websocket.py
├── services/            # Business logic
│   ├── transcription.py # Deepgram integration
│   ├── extraction.py    # Claude extraction pipeline
│   ├── knowledge_graph.py # Neo4j operations
│   ├── embeddings.py    # OpenAI + pgvector
│   ├── retrieval.py     # Hybrid retrieval + rerank
│   └── chat.py          # Chat with Claude
├── models/
│   ├── database.py      # Supabase client
│   └── schemas.py       # Pydantic models
└── utils/
    └── prompts.py       # LLM prompts
```

## Data Flow

### Recording Flow
1. Frontend starts recording, calls `POST /api/recordings`
2. Audio streams via WebSocket to `/ws/transcribe/{id}`
3. Deepgram transcribes in real-time, segments saved to Supabase
4. When recording ends, extraction pipeline runs:
   - Topic detection
   - Decision/insight/task extraction
   - Entity extraction
   - Knowledge graph sync (Neo4j)
   - Embedding generation (pgvector)

### Chat Flow
1. User sends message to `POST /api/chat`
2. Hybrid retrieval:
   - Query expansion (Claude)
   - Graph search (Neo4j)
   - Vector search (pgvector)
   - Merge and dedupe
   - Rerank (Claude)
3. Build prompt with retrieved context
4. Generate response (Claude Opus 4.5)
5. Return response with source citations

## Development

### Running Tests
```bash
uv run pytest
```

### Code Quality
```bash
uv run ruff check .
uv run mypy src
```

### Docker Build
```bash
docker build -t ambient-backend .
docker run -p 8000:8000 --env-file .env ambient-backend
```
