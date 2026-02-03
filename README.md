# Autonomous Codebase Engine

An AI system that listens to dev meetings and autonomously prototypes code changes in isolated sandboxes. Humans approve merges, not edits.

## Core Thesis

**AI can make sense of unstructured dev conversations and translate them into working code.**

Instead of extracting individual tasks and applying them chaotically, take the WHOLE transcript and apply it HOLISTICALLY against the full codebase context.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        DEV MEETING                               │
│  "Let's add a dark mode toggle... and refactor the auth..."     │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                     RED BOX ENGINE                               │
│  Transcribe → Deduplicate → Extract → Store in Brain            │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    SUGGESTION ENGINE                             │
│  Takes: Transcript + Org Context + Codebase                     │
│  Produces: HOLISTIC implementation suggestions                   │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    SANDBOX EXECUTION                             │
│  Each suggestion gets a GIT WORKTREE                            │
│  Claude Code runs in worktree with full context                 │
│  Agent can iterate without messing up main                      │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    APPROVAL INTERFACE                            │
│  - .claude/suggestions/ files for IDE integration               │
│  - API for approve/reject                                        │
│  Human approves MERGES, not individual edits                    │
└─────────────────────────────────────────────────────────────────┘
```

## Quick Start

### 1. Setup

```bash
# Clone the repo
cd herlabs_autonomous_codebase_v1

# Install dependencies
pip install -e .

# Copy environment template
cp .env.example .env
# Edit .env with your API keys

# Run database migrations (in Supabase SQL editor)
# Copy contents of schema.sql
```

### 2. Start the server

```bash
python -m src.main
```

### 3. Register a project

```bash
curl -X POST http://localhost:8000/api/projects \
  -H "Content-Type: application/json" \
  -d '{
    "name": "my-app",
    "path": "/path/to/my-app"
  }'
```

### 4. Paste a meeting transcript

```bash
curl -X POST http://localhost:8000/api/transcripts/paste \
  -H "Content-Type: application/json" \
  -d '{
    "text": "We should add a logout button to the header. Make sure it clears the session.",
    "project_id": "<project-id-from-step-3>"
  }'
```

### 5. Execute the suggestion

```bash
# Get suggestions
curl http://localhost:8000/api/suggestions

# Execute one
curl -X POST http://localhost:8000/api/suggestions/<suggestion-id>/execute
```

### 6. Review and approve

```bash
# Check execution status
curl http://localhost:8000/api/executions/suggestion/<suggestion-id>

# View diff
curl http://localhost:8000/api/suggestions/<suggestion-id>/diff

# Approve (merges to main)
curl -X POST http://localhost:8000/api/suggestions/<suggestion-id>/approve
```

## API Endpoints

### Projects
- `POST /api/projects` - Register a new codebase
- `GET /api/projects` - List registered projects
- `GET /api/projects/{id}` - Get project details
- `POST /api/projects/{id}/reindex` - Re-index project

### Transcripts
- `POST /api/transcripts/paste` - Paste transcript and generate suggestion
- `GET /api/transcripts/engine/status` - Get Red Box Engine status
- `POST /api/transcripts/engine/process` - Manually trigger engine

### Suggestions
- `GET /api/suggestions` - List suggestions
- `GET /api/suggestions/{id}` - Get suggestion details
- `POST /api/suggestions/{id}/execute` - Execute suggestion
- `GET /api/suggestions/{id}/diff` - Get diff preview
- `POST /api/suggestions/{id}/approve` - Approve and merge
- `POST /api/suggestions/{id}/reject` - Reject suggestion

### Executions
- `GET /api/executions` - List executions
- `GET /api/executions/{id}` - Get execution details

### Chunks (for recording integration)
- `POST /api/chunks` - Ingest a transcript chunk
- `POST /api/chunks/batch` - Batch ingest chunks
- `GET /api/chunks/status` - Get chunk processing status

### WebSocket
- `WS /ws/transcribe` - Real-time transcription endpoint

## IDE Integration

When a suggestion is created, markdown files are generated in the project:

```
.claude/suggestions/
  index.md              # Overview of all suggestions
  suggestion-abc123.md  # Details for each suggestion
```

Any Claude Code session can read these files to understand pending suggestions.

## Configuration

Required environment variables (see `.env.example`):

- `SUPABASE_URL` - Supabase project URL
- `SUPABASE_ANON_KEY` - Supabase anon key
- `SUPABASE_SERVICE_ROLE_KEY` - Supabase service role key
- `DEEPGRAM_API_KEY` - For transcription
- `OPENAI_API_KEY` - For embeddings
- `ANTHROPIC_API_KEY` - For extraction and suggestions

## Tech Stack

- **Backend**: Python 3.11+ / FastAPI
- **Storage**: Supabase (PostgreSQL + pgvector)
- **LLM**: Claude (Haiku for extraction, Sonnet for planning)
- **Transcription**: Deepgram Nova-2
- **Embeddings**: OpenAI text-embedding-3-small
- **Execution**: Claude Code CLI

## Key Design Decisions

### Worktree Isolation
Every suggestion gets its own git worktree. The agent NEVER touches the main directory. Merge only on explicit approval.

### Holistic Application
Don't extract individual tasks. Take the WHOLE transcript + WHOLE context and generate a unified implementation plan.

### IDE-First Visibility
Markdown files in `.claude/suggestions/` mean any Claude Code session can explain what's pending without a separate app.

## Reference

The `reference/` directory contains code from the Ambient project that demonstrates the core patterns:
- V2 unified engine architecture (chunk processing, conversation detection)
- Extraction pipeline (Claude Haiku for structured extraction)
- Multi-device deduplication

## Status

Phase 1 complete - MVP core functionality implemented.

See [VISION.md](./VISION.md) for the full architecture and future phases.
