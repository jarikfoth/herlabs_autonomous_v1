# Ambient - Master Context

> **The goal:** Samantha from Her, but for work. A sovereign intelligence that understands your company and acts on its behalf.

---

## Elevator Pitch

> "Everything you dump into Notion anyway - meetings, docs, decisions - imagine it automatically training a company brain. You already capture it. This makes it useful. Instead of dumping and manually digging through folders, you ask a central intelligence that learns what's going on. No more losing proprietary knowledge to OpenAI. 10x faster workflows. Your knowledge becomes your edge - ready for the post-AI era."

**One-liner:** "You capture everything anyway. This makes it think."

---

## What Ambient Is

A **Knowledge Gardener** - an always-running intelligence layer that:
1. **Captures** everything (meetings, conversations, context) automatically
2. **Synthesizes** a living understanding of the company - not facts, but meaning
3. **Surfaces** what matters - the AI decides what to show, not a fixed schema
4. **Acts** on detected intent - say something, watch it happen

**Core insight:** Company context is the leverage. The system's value comes from understanding the organization holistically, not from storing and retrieving isolated facts.

---

## Intelligence Architecture

### Core IP: The Knowledge Gardener

The Gardener is the differentiator. It is NOT a fixed schema that forces knowledge into predetermined buckets. Instead:

1. **Extraction** asks the LLM to identify what matters (topics, decisions, insights, implications) - the LLM decides, not a hardcoded list
2. **Synthesis** asks the LLM to maintain holistic understanding - themes, tensions, trajectory emerge dynamically from the data
3. **The Gardener tends the garden** - it determines what's important to remember, creates the appropriate "buckets" dynamically, connects them, and prunes/cleans over time

The `Theme`, `Tension`, `Prediction` models are containers for whatever the LLM identifies - not predefined categories. The system learns what matters to THIS company, not what we assumed would matter.

**Attention Manifest (feedback loop):** After each synthesis, the Gardener generates a manifest telling extraction what to focus on next. This creates a living, evolving focus that adapts to the company's current state.

### The Shift (Old vs New Thinking)

| Before | After |
|--------|-------|
| Extract facts → Store in DB → Query on demand | Continuous synthesis → Living model → Intelligent output |
| Fixed categories (topics, decisions, tasks) | AI-determined structure based on what matters now |
| Dashboard = SQL aggregation | Dashboard = AI's interpretation of company state |
| User asks, system retrieves | System understands, surfaces what's relevant |

### Intelligence Levels

| Level | Name | Description | Status |
|-------|------|-------------|--------|
| 1 | Reactive | You say something, agent does it | Working |
| 2 | Contextual | Agent knows company history, cross-references | Working |
| 3 | Synthesizing | Agent maintains holistic company understanding | **Building** |
| 4 | Proactive | Agent notices patterns, acts before you ask | Planned |
| 5 | Ambient | Full second brain - connects dots you can't see | Vision |

**Current focus:** Level 3 - the Sovereign Brain / Knowledge Gardener

---

## The Sovereign Brain

### Concept

A persistent intelligence that maintains "Company State" - not a database of facts, but a synthesized understanding:

- **Active Themes**: What is this company focused on right now?
- **Open Tensions**: Where are goals/people/timelines in conflict?
- **Trajectory**: Where are things heading?
- **Recent Shifts**: What changed?
- **Predictions**: What might happen next?

### How It Works

```
Recording → Transcribe → Extraction (LLM)
                              │
              ┌───────────────┴───────────────┐
              ↓                               ↓
         Supabase                          Neo4j
   (topics, decisions,              (nodes, IMPACTS,
    insights, embeddings)            RELATES_TO edges)
              │                               │
              └───────────┬───────────────────┘
                          ↓
                    Synthesis (LLM)
                   reads from BOTH stores
                          │
              ┌───────────┴───────────────┐
              ↓                           ↓
       CompanyState                  Neo4j write
  (themes, tensions,            (Theme/Tension nodes
   trajectory, predictions)      synced back to graph)
              │
              ↓
       Dashboard (LLM)
  reads CompanyState + stats
  decides what to surface
              │
              ↓
    Attention Manifest
  (feedback to extraction)
```

**Key points:**
- Synthesis reads from BOTH Supabase (raw extractions) AND Neo4j (graph relationships)
- CompanyState is persisted to Supabase as JSONB, but Theme/Tension nodes are also written to Neo4j
- Retrieval (chat/RAG) queries BOTH vector search (Supabase) AND graph search (Neo4j), merged and reranked
- The Attention Manifest closes the loop: synthesis tells extraction what to focus on next

The synthesis layer is the key differentiator. It doesn't wait to be asked - it maintains understanding continuously and decides what's worth surfacing.

### Output Philosophy

The dashboard (or any surface) is just one rendering of company understanding. There's no fixed schema of "topics, decisions, tasks." The AI looks at the company state and decides:

- What sections to show
- What's important right now
- What tensions need attention
- What predictions to highlight

This is "Step 0" (the dough) being formed into "Step 1" (useful output).

---

## Technical Architecture

### Data Flow (Simplified)

```
Record → Transcribe → Extract → Store (Supabase + Neo4j) → Synthesize → Output
```

### Services

| Service | Provider | Purpose |
|---------|----------|---------|
| TranscriptionService | Deepgram Nova-2 | Real-time transcription + speaker diarization |
| ExtractionService | Claude Opus | Extract decisions, insights, tasks, implications; uses Attention Manifest for focus |
| EmbeddingService | OpenAI | Generate embeddings for semantic search |
| KnowledgeGraphService | Neo4j | Store nodes and IMPACTS/RELATES_TO relationships |
| RetrievalService | Hybrid | Vector (Supabase) + graph (Neo4j) + LLM reranking with CompanyState context |
| **KnowledgeGardener** | Claude Opus | **Synthesis: maintain CompanyState, generate dashboard, reflection/pruning** |
| ChatService | Claude Opus | Answer questions with RAG context + company intelligence |

### Database Schema

**Supabase (PostgreSQL + pgvector)**
- `recordings` - Recording metadata & lifecycle
- `transcript_segments` - Individual transcript pieces
- `embeddings` - Vector embeddings for semantic search
- `insights` - Extracted decisions, insights, topics
- `agent_tasks` - Detected action items
- `company_state` - **Sovereign brain state (JSONB)**

**Neo4j (Knowledge Graph)**
- Nodes: Person, Recording, Decision, Topic, Insight, Task, Concept, **Theme, Tension, Prediction**
- Relationships: CONTAINS, DISCUSSED_IN, MADE, IMPACTS, RELATES_TO
- Theme/Tension/Prediction nodes are synced from CompanyState after each synthesis

---

## Codebase Structure

```
ambient-dev/
├── jay/                        # Jay's workspace (deployed to Railway)
│   ├── backend/                # FastAPI Python backend
│   │   ├── src/
│   │   │   ├── api/           # HTTP + WebSocket endpoints
│   │   │   ├── services/      # Business logic (incl. synthesis.py)
│   │   │   ├── models/        # Database + schemas (incl. company_state.py)
│   │   │   └── utils/         # LLM prompts
│   │   └── pyproject.toml     # Python deps (uv)
│   │
│   ├── clients/web-dashboard/ # Next.js frontend
│   │   └── src/
│   │       ├── app/           # Next.js app router
│   │       ├── components/    # React components
│   │       └── lib/           # API client
│   │
│   └── context.jay.md         # THIS FILE
│
├── adrian/                     # Adrian's workspace
├── CLAUDE.md                   # Instructions for Claude Code
└── README.md
```

---

## Infrastructure

### Services

| Service | URL |
|---------|-----|
| Backend API | `https://api-backend-production-4aaa.up.railway.app` |
| Web Dashboard | Railway (ambient-dev-dashboard) |
| Supabase | See `SUPABASE_URL` env var |
| Neo4j Aura | See `NEO4J_URI` env var |

### Deployment

```bash
# Deploy backend
cd jay/backend && railway up --service api-backend --detach

# Deploy frontend
cd jay/clients/web-dashboard && railway up --service ambient-dev-dashboard --detach
```

### Environment Variables

```
ANTHROPIC_API_KEY     # Claude API
OPENAI_API_KEY        # Embeddings
DEEPGRAM_API_KEY      # Transcription
SUPABASE_URL          # Postgres + pgvector
SUPABASE_SERVICE_KEY  # Supabase auth
NEO4J_URI             # Knowledge graph
NEO4J_USER / NEO4J_PASSWORD
```

---

## Current Status

### Working
- Recording creation, transcription, storage
- Extraction pipeline (decisions, insights, tasks, implications)
- Knowledge graph sync with IMPACTS/RELATES_TO relationships
- Hybrid retrieval (vector + graph + reranking)
- Chat with RAG context
- Long recording stability (4-6 hour sessions)
- **Sovereign Brain / Synthesis Layer** - maintains holistic company understanding
- **Dynamic dashboard** - AI-generated sections (themes, tensions, predictions)
- **Event-driven synthesis** - triggers after each extraction

### In Progress
- Refinement of synthesis prompts (quality iteration)
- Tension detection tuning

### Planned
- Notification system (push significant changes)
- Daily digest generation
- Prediction tracking (confirm/invalidate predictions over time)
- Proactive surfacing ("you should know about this")
- External integrations (Slack, GitHub, Calendar)

---

## API Endpoints

### Brain (Sovereign Intelligence)
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/brain/state` | GET | Get current company state (themes, tensions, trajectory) |
| `/api/brain/synthesize` | POST | Trigger synthesis operation |
| `/api/brain/dashboard` | GET | Get AI-generated dashboard content |
| `/api/brain/dashboard/refresh` | POST | Force refresh dashboard (invalidate cache) |
| `/api/brain/cache/status` | GET | Check dashboard cache status |
| `/api/brain/cache/invalidate` | POST | Manually invalidate caches |

### Dashboard
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/dashboard/synthesis` | GET | Get dashboard (uses brain by default) |
| `/api/dashboard/synthesis?use_brain=false` | GET | Legacy SQL-only dashboard |
| `/api/dashboard/synthesis/legacy` | GET | Always-legacy dashboard |

---

## Development Commands

```bash
# Backend
cd jay/backend
uv run uvicorn src.main:app --reload    # Local dev at :8000

# Frontend
cd jay/clients/web-dashboard
npm run dev                              # Local dev at :3000

# Database
npx supabase migration new <name>        # New migration

# Quick health check
curl https://api-backend-production-4aaa.up.railway.app/api/health

# Trigger manual synthesis
curl -X POST https://api-backend-production-4aaa.up.railway.app/api/brain/synthesize

# Get company state
curl https://api-backend-production-4aaa.up.railway.app/api/brain/state
```

---

## Key Context

- Default user ID: `00000000-0000-0000-0000-000000000001`
- Railway project: `ambient-dev-dashboard`
- Railway is CLI-deploy only (not connected to GitHub auto-deploy)
- Transcripts saved immediately (safe even if extraction fails)

---

## Other Docs

| Doc | When to read |
|-----|--------------|
| `docs/VISION.md` | Full vision, why this wins |
| `docs/ARCHITECTURE.md` | Deep technical detail |
| `CLAUDE.md` | Instructions for Claude Code |
