# Ambient V2: Unified Engine Architecture

> This document describes the target architecture after the recording-to-engine rebuild.
> Based on architecture meeting transcript (2024) and /jay codebase analysis.

---

## Executive Summary

**Before (V1):** Each device creates a "recording" -> per-recording extraction -> results race to brain
**After (V2):** All devices stream chunks -> ONE engine processes everything -> unified brain writes

Key principle: **"There is no recording concept. You're using it to transcribe your vocal life into one brain."**

---

## Data Flow Diagram

```
                                    DEVICE LAYER
    ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
    │  Anton's    │     │  Elias's    │     │  Lucas's    │
    │    Mac      │     │    Mac      │     │    Mac      │
    └──────┬──────┘     └──────┬──────┘     └──────┬──────┘
           │                   │                   │
           │ chunk every       │ chunk every       │ chunk every
           │ 30-60 seconds     │ 30-60 seconds     │ 30-60 seconds
           ▼                   ▼                   ▼
    ════════════════════════════════════════════════════════
                         INGESTION LAYER
    ┌─────────────────────────────────────────────────────┐
    │                   POST /api/chunks                   │
    │  { org_id, device_id, timestamp, text }             │
    └─────────────────────────────────────────────────────┘
                              │
                              ▼
    ┌─────────────────────────────────────────────────────┐
    │                    chunks table                      │
    │  Raw storage - NEVER deleted, serves as backup      │
    │  id | org_id | device_id | timestamp | text | proc  │
    └─────────────────────────────────────────────────────┘
    ════════════════════════════════════════════════════════
                         ENGINE LAYER
    ┌─────────────────────────────────────────────────────┐
    │                      ENGINE                          │
    │         (Runs every 5 min per org, isolated)        │
    │                                                      │
    │  1. AGGREGATE: Fetch unprocessed chunks             │
    │  2. DETECT: Group by similarity (same conversation) │
    │  3. DEDUPLICATE: Merge overlapping chunks           │
    │  4. EXTRACT: Run extraction prompts (reused)        │
    │  5. WRITE: Persist to brain (no recording_id)       │
    │  6. NOTIFY: Trigger Gardener synthesis              │
    └─────────────────────────────────────────────────────┘
                              │
                              ▼
    ════════════════════════════════════════════════════════
                          BRAIN LAYER
    ┌─────────────────────────────────────────────────────┐
    │                       BRAIN                          │
    │            (Single source of truth)                  │
    │                                                      │
    │  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐ │
    │  │   Neo4j     │  │  Supabase   │  │ CompanyState│ │
    │  │             │  │             │  │             │ │
    │  │ Topic       │  │ insights    │  │ tensions    │ │
    │  │ Fact        │  │ decisions   │  │ themes      │ │
    │  │ Decision    │  │ tasks       │  │ predictions │ │
    │  │ Person      │  │ topics      │  │ trajectory  │ │
    │  │ Concept     │  │             │  │ attention   │ │
    │  │             │  │             │  │ manifest    │ │
    │  │ NO RECORDING│  │ NO recording│  │             │ │
    │  │ NODE        │  │ FK          │  │             │ │
    │  └─────────────┘  └─────────────┘  └─────────────┘ │
    └─────────────────────────────────────────────────────┘
                              │
    ┌─────────────────────────┴─────────────────────────┐
    │                                                    │
    ▼                                                    ▼
    ════════════════════════════════════════════════════════
                        OUTPUT LAYER
    ┌──────────────────────┐    ┌──────────────────────┐
    │      DASHBOARD       │    │       AGENTS         │
    │                      │    │                      │
    │ - Weekly briefing    │    │ - Chat/RAG           │
    │ - Tensions           │    │ - Task execution     │
    │ - Decisions          │    │ - Search             │
    │ - Themes             │    │                      │
    │                      │    │                      │
    │ NO "recordings" tab  │    │ Queries brain only   │
    │ NO transcript viewer │    │ Never sees raw chunks│
    └──────────────────────┘    └──────────────────────┘
    ════════════════════════════════════════════════════════
                        GARDENER LAYER
    ┌─────────────────────────────────────────────────────┐
    │                     GARDENER                         │
    │            (Unchanged - already source-agnostic)    │
    │                                                      │
    │  - Synthesis (full, incremental, update)            │
    │  - Tension detection                                │
    │  - Theme detection                                  │
    │  - Trajectory analysis                              │
    │  - Predictions                                      │
    │  - Attention manifest -> feeds back to Engine       │
    │  - Source quality learning                          │
    │  - Reflection cycles                                │
    │                                                      │
    │  Trigger: on_engine_cycle_complete(org_id)          │
    └─────────────────────────────────────────────────────┘
```

---

## Engine Detail

### Input Format

```python
class Chunk:
    id: UUID
    org_id: UUID
    device_id: UUID           # Which Mac it came from
    timestamp: datetime       # When it was spoken
    text: str                 # Raw transcript text
    processed: bool = False   # Engine marks True after processing

    # Future extensions (not MVP):
    # location: str | None
    # voice_fingerprint: bytes | None
```

### Processing Logic

```python
class Engine:
    """ONE unified engine per org - replaces per-recording extraction."""

    async def process_window(self, org_id: UUID, window_minutes: int = 5):
        # Step 1: Aggregate unprocessed chunks
        chunks = await self.db.query(
            "SELECT * FROM chunks WHERE org_id = $1 AND processed = false "
            "AND timestamp > now() - interval '$2 minutes'",
            org_id, window_minutes
        )

        if not chunks:
            return  # Nothing to process

        # Step 2: Detect conversations (similarity grouping)
        conversations = await self.detect_conversations(chunks)

        # Step 3: For each unique conversation
        for convo in conversations:
            # Merge overlapping chunks into single text
            merged_text = self.merge_chunks(convo.chunks)

            # Step 4: Extract using EXISTING extraction logic
            result = await self.extraction_service.extract_from_text(
                text=merged_text,
                source_metadata={
                    "device_ids": convo.device_ids,
                    "time_range": (convo.start, convo.end),
                    "source_type": "ambient_capture",
                }
            )

            # Step 5: Write to brain (NO recording_id)
            await self.sync_to_brain(org_id, result)

        # Step 6: Mark chunks as processed (but keep data)
        await self.db.execute(
            "UPDATE chunks SET processed = true WHERE id = ANY($1)",
            [c.id for c in chunks]
        )

        # Step 7: Notify Gardener
        await self.gardener.on_engine_cycle_complete(org_id)

    async def detect_conversations(self, chunks: list[Chunk]) -> list[Conversation]:
        """Group chunks that are the same conversation from multiple devices."""
        # Strategy: Embedding similarity + time proximity
        # Implementation options in docs
        pass
```

### Similarity Detection Strategy

Options:

1. **Pure LLM** (simple, accurate, slower)
2. **Embedding + Time** (fast, scalable)
3. **Hybrid** (recommended) - embeddings for initial clustering, LLM for edge cases

---

## Brain Schema Changes

### Neo4j: Remove Recording Node

**Before:**
```cypher
(Recording)-[:CONTAINS]->(TranscriptSegment)
(Recording)-[:DISCUSSED]->(Topic)
(Decision)-[:MADE_IN]->(Recording)
```

**After:**
```cypher
(Topic)-[:CONTAINS]->(Fact)
(Decision)-[:ABOUT]->(Topic)
(Person)-[:MENTIONED_IN]->(Decision)
```

### Supabase: Remove recording_id FKs

**Tables to modify:**
- `insights` - remove recording_id, add time_range or just org_id
- `agent_tasks` - remove recording_id
- `topic_occurrences` - remove recording_id, add time_range

**New table:**
```sql
CREATE TABLE chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id),
    device_id UUID NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    text TEXT NOT NULL,
    processed BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_chunks_org_processed ON chunks(org_id, processed);
CREATE INDEX idx_chunks_timestamp ON chunks(timestamp);
```

---

## API Changes

### Removed Endpoints
```
DELETE /api/recordings/*
DELETE /ws/record/{recording_id}
```

### New Endpoints
```
POST   /api/chunks                 # Ingest chunk from device
GET    /api/chunks/status          # Check chunks received
POST   /api/engine/trigger         # Manually trigger engine cycle
GET    /api/engine/status          # Engine health/last run
```

### Preserved Endpoints
```
GET    /api/brain/*               # Unchanged - already brain-only
POST   /api/chat/*                # Unchanged - RAG from brain
GET    /api/search/*              # Unchanged - searches brain
```

---

## Frontend Changes

### Removed
- RecordingSidebar
- DetailPanel (transcript viewer)
- Recording status indicators

### Preserved
- OrgDashboard (briefings)
- ChatPanel
- DecisionLog
- TopicSidebar
- NewsFeed
- SearchBar
- TaskExecutionPanel
- Team settings
- Integrations

---

## Feature Preservation Checklist

| Feature | Status | Notes |
|---------|--------|-------|
| Real-time transcription | MODIFIED | Mac sends chunks instead |
| Extraction | PRESERVED | Same prompts, Engine orchestrates |
| Knowledge Graph | PRESERVED | Same nodes, no Recording hub |
| Gardener + CompanyState | PRESERVED | Already source-agnostic |
| Chat/RAG | PRESERVED | Queries brain |
| Search | PRESERVED | Hybrid search unchanged |
| Task execution | PRESERVED | Independent of recordings |
| Notion import | MODIFIED | Creates chunks instead |
| News feed | PRESERVED | ProactiveEvents from Gardener |
| Dashboard | MODIFIED | Remove recording widgets |
| Feedback system | PRESERVED | Votes on decisions/insights |
| Topics | PRESERVED | From Engine extraction |

---

## Success Criteria

1. **No duplicate entries** - Same conversation from 2 devices = 1 brain entry
2. **No race conditions** - Engine serializes writes to brain
3. **Dashboard works** - All widgets render from brain only
4. **Agent works** - Chat answers questions from brain only
5. **Gardener works** - Synthesis runs after engine cycles
6. **Raw data preserved** - Chunks table never deleted

---

## References

- Architecture meeting: `/docs/meeting transcript.rtf`
- Conversation context: `/docs/engine-rebuild-conversation.md`
- Current codebase: `/jay/`
