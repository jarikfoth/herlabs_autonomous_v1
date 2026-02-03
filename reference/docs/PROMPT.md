# Ambient Backend - Company Brain

You are building the backend for Ambient, an ambient intelligence platform that captures conversations and powers a "company brain" chat interface. The frontend (Next.js) already exists at `/clients/web-dashboard/`.

## Project Location
- Backend: `/backend/` (create if not exists)
- Frontend: `/clients/web-dashboard/` (exists, connect to it)

## Architecture Overview

```
Frontend (Next.js) ←→ FastAPI Backend
                           │
         ┌─────────────────┼─────────────────┐
         │                 │                 │
         ▼                 ▼                 ▼
   Deepgram API      Neo4j Aura       Supabase
   (transcription)   (knowledge       (pgvector +
                      graph)           raw storage)
         │                 │                 │
         └─────────────────┼─────────────────┘
                           │
                     Claude APIs
              (extraction, rerank, chat)
```

## Tech Stack (Non-negotiable)
- **Backend**: Python 3.11+, FastAPI, uv for package management
- **Transcription**: Deepgram streaming API
- **Knowledge Graph**: Neo4j Aura (cloud)
- **Vector Store**: Supabase pgvector
- **Embeddings**: OpenAI text-embedding-3-small
- **LLM**: Claude (Haiku for extraction/rerank, Opus 4.5 for chat)
- **Auth**: Supabase Auth

## Services to Build (in order)

### 1. Project Scaffold
- `/backend/` with FastAPI app structure
- `pyproject.toml` with uv
- Environment config (.env.example)
- Docker Compose for local dev (Neo4j, Supabase local if needed)

### 2. Database Layer
**Supabase Tables:**
```sql
-- recordings
id, user_id, created_at, duration_seconds, origin, location, status (recording|processing|complete)

-- transcript_segments
id, recording_id, speaker_id, text, start_time, end_time, created_at

-- speakers
id, user_id, name, role, external_id (for matching across recordings)

-- embeddings (pgvector)
id, segment_id, embedding vector(1536), chunk_text, topic_label

-- insights
id, recording_id, type (decision|topic|insight), title, summary, confidence, timestamp

-- agent_tasks
id, recording_id, title, description, suggested_prompt, status
```

**Neo4j Schema:**
```cypher
// Nodes
(:Person {id, name, role})
(:Recording {id, date, origin, location})
(:TranscriptSegment {id, text, start_time})
(:Decision {id, title, summary, confidence})
(:Topic {id, name})
(:Insight {id, title, summary})
(:Task {id, title, status})

// Relationships
(Person)-[:PARTICIPATED_IN]->(Recording)
(Person)-[:SAID]->(TranscriptSegment)
(Person)-[:MADE]->(Decision)
(Decision)-[:DISCUSSED_IN]->(Recording)
(Decision)-[:ABOUT]->(Topic)
(Recording)-[:CONTAINS]->(TranscriptSegment)
(Insight)-[:DERIVED_FROM]->(TranscriptSegment)
(Task)-[:ORIGINATED_FROM]->(Recording)
(TranscriptSegment)-[:ABOUT]->(Topic)
```

### 3. Audio & Transcription Service
- WebSocket endpoint: `/ws/transcribe`
- Receives audio chunks from frontend (Web Audio API)
- Streams to Deepgram, receives transcripts
- Saves segments to Supabase in real-time
- Returns transcript segments to frontend via WebSocket

### 4. Extraction Pipeline (Batch)
Triggered when recording ends. Uses Claude Haiku.

**Extract from full transcript:**
1. **Topic boundaries** - detect where conversation shifts topic
2. **Speakers** - identify who said what (if not already tagged)
3. **Decisions** - explicit decisions made (with confidence)
4. **Insights** - key observations, data points mentioned
5. **Tasks** - action items, commitments, follow-ups
6. **Entities** - people, projects, dates mentioned

**Output format per extraction:**
```json
{
  "topics": [{"start_segment_id": "...", "end_segment_id": "...", "label": "API Refactor Discussion"}],
  "decisions": [{"title": "...", "summary": "...", "confidence": "high|medium|low", "segment_ids": [...]}],
  "insights": [...],
  "tasks": [...],
  "entities": {"people": [...], "projects": [...], "dates": [...]}
}
```

### 5. Knowledge Graph Service
- Sync extracted data to Neo4j after extraction
- Create/update nodes and relationships
- Entity resolution (match "Sarah" across recordings to same Person node)
- Provide graph query methods for retrieval

### 6. Embedding Service
- After topic-based chunking, embed each chunk
- Use OpenAI text-embedding-3-small
- Store in Supabase pgvector
- Chunk = transcript segments within a topic boundary + topic label

### 7. Retrieval Service (Hybrid)
**Input:** User query string
**Output:** Ranked list of relevant context chunks

Pipeline:
1. **Query expansion** - use Claude to expand query terms
2. **Graph query** - Cypher query for relevant entities/relationships
3. **Vector search** - pgvector similarity search (top 20)
4. **Merge & dedupe** - combine results
5. **Rerank** - Claude Haiku scores relevance (return top 5-8)

### 8. Chat Service
- Endpoint: `POST /api/chat`
- Input: `{message: string, conversation_id: string}`
- Uses retrieval service to get context
- Builds prompt with: system instructions + retrieved context + conversation history + user message
- Calls Claude Opus 4.5
- Streams response back
- Includes source citations in response

**System prompt template:**
```
You are the AI assistant for [Company]. You have access to:
1. Your general knowledge (use for technical questions, best practices, etc.)
2. The company's conversation history (meetings, discussions, decisions)

When answering:
- If relevant company context exists, reference it with citations
- Combine company context with your expertise
- If no relevant company context, answer from general knowledge
- Be conversational but precise

COMPANY CONTEXT:
{retrieved_chunks_with_sources}

CONVERSATION HISTORY:
{recent_messages}
```

### 9. API Endpoints

```
# Recording
POST   /api/recordings              - Start new recording
PATCH  /api/recordings/{id}         - Update recording (end, metadata)
GET    /api/recordings              - List recordings (paginated, by date)
GET    /api/recordings/{id}         - Get recording with transcript & insights
DELETE /api/recordings/{id}         - Delete recording

# Transcription
WS     /ws/transcribe/{recording_id} - Real-time transcription stream

# Chat
POST   /api/chat                    - Send message, get response (streaming)
GET    /api/chat/conversations      - List conversations
GET    /api/chat/conversations/{id} - Get conversation history

# Search (for sidebar/filtering)
GET    /api/search?q=...            - Search across recordings/insights
```

### 10. Frontend Integration
Update `/clients/web-dashboard/` to:
- Replace mock data with real API calls
- Implement WebSocket audio streaming
- Connect chat interface to `/api/chat`
- Handle loading/error states
- Environment config for API URL

## File Structure

```
/backend/
├── pyproject.toml
├── .env.example
├── docker-compose.yml
├── alembic/                    # DB migrations
├── src/
│   ├── __init__.py
│   ├── main.py                 # FastAPI app
│   ├── config.py               # Settings from env
│   ├── dependencies.py         # DI container
│   │
│   ├── api/
│   │   ├── __init__.py
│   │   ├── recordings.py
│   │   ├── chat.py
│   │   ├── search.py
│   │   └── websocket.py
│   │
│   ├── services/
│   │   ├── __init__.py
│   │   ├── transcription.py    # Deepgram integration
│   │   ├── extraction.py       # Batch extraction pipeline
│   │   ├── knowledge_graph.py  # Neo4j operations
│   │   ├── embeddings.py       # OpenAI + pgvector
│   │   ├── retrieval.py        # Hybrid retrieval + rerank
│   │   └── chat.py             # Chat with Claude
│   │
│   ├── models/
│   │   ├── __init__.py
│   │   ├── database.py         # SQLAlchemy/Supabase models
│   │   └── schemas.py          # Pydantic schemas
│   │
│   └── utils/
│       ├── __init__.py
│       └── prompts.py          # All LLM prompts
│
└── tests/
    └── ...
```

## Environment Variables (.env.example)

```
# Supabase
SUPABASE_URL=
SUPABASE_KEY=
SUPABASE_SERVICE_KEY=

# Neo4j Aura
NEO4J_URI=
NEO4J_USER=
NEO4J_PASSWORD=

# Deepgram
DEEPGRAM_API_KEY=

# OpenAI (embeddings)
OPENAI_API_KEY=

# Anthropic (Claude)
ANTHROPIC_API_KEY=

# App
API_HOST=0.0.0.0
API_PORT=8000
FRONTEND_URL=http://localhost:3000
```

## Success Criteria

The backend is complete when:
1. [ ] Can start/stop recording and receive real-time transcription
2. [ ] Extraction pipeline processes recordings and populates Neo4j + pgvector
3. [ ] Chat endpoint returns contextual responses with source citations
4. [ ] Frontend connects to real backend (no more mock data for core flows)
5. [ ] All API endpoints functional and tested
6. [ ] Docker Compose spins up local dev environment
7. [ ] README with setup instructions

## Working Style

1. **Build incrementally** - get each service working before moving to next
2. **Test as you go** - verify each component works
3. **Check existing code** - frontend types in `/clients/web-dashboard/src/types/` define expected shapes
4. **Abstract interfaces** - services should be swappable (per HANDOFF.md)
5. **No shortcuts** - find root causes, no temporary fixes

## Completion

When ALL success criteria are met and the system works end-to-end:

<promise>BACKEND COMPLETE</promise>
