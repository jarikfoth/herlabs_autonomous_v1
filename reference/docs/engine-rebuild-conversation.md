# Engine Rebuild Conversation - Full Context

> This document captures the complete conversation that led to the V2 Engine architecture plan.
> Use this as context for future Claude Code agents working on related features.

---

## Background

A 76-minute architecture meeting was recorded discussing a fundamental shift in how Ambient processes information. The meeting transcript was analyzed against the existing /jay codebase to produce a rebuild plan.

**Key insight from meeting**: Kill the "recording" concept entirely. ONE unified engine processes ALL chunks from ALL devices together, does similarity detection and deduplication, then writes to brain. Dashboard and agents ONLY query the brain, never raw transcripts.

---

## Meeting Transcript Location

`/Users/jarikfoth/Desktop/ambient-dev/docs/meeting transcript.rtf`

Key quotes from meeting:
- [43:08] "Do we even need this recording thing? Right? No. Do we need the individual sessions? No."
- [66:57-67:05] "All of it goes to this one engine... that basically makes sense of what has happened"
- [71:12-71:28] "device ID, chunk, and that's it. The prompt is figure out what happened."
- [74:26-74:33] "this simplifies the concept of five parallel recordings, five parallel extractions to only this one thing"

---

## Current Architecture Analysis

### Current /jay Data Flow (V1)
```
Mac App → POST /recordings/upload → creates Recording row
         → triggers extraction job (per-recording)
         → extraction writes to: Neo4j (Recording→Topics→Facts), Supabase (insights, tasks)
         → Gardener reads from brain tables, operates on CompanyState
```

### Recording Dependencies Found
- 187 occurrences of `recording_id` across 10 service files
- 25 FK references to recording_id in Supabase
- 60+ Neo4j methods route through Recording node
- 22 files with recording coupling

### Reusable Components (~30%)
- **CompanyState model** - already unified, not recording-scoped
- **Gardener agents** - already source-agnostic
- **Extraction prompts** - what-to-extract logic is reusable
- **Dashboard UI** - just point at brain-only APIs
- **Neo4j concepts** - Topic, Fact, Decision nodes (not Recording)

### Components Needing Rewrite (~70%)
- Extraction orchestration (per-recording jobs)
- Data model (25 FKs to recordings)
- Neo4j graph (60+ methods)
- Recording-based APIs

---

## Target Architecture (V2)

### New Data Flow
```
Device A ─┐                    ┌─→ Dashboard
Device B ─┼─→ Chunks ─→ ENGINE ─→ Brain
Device C ─┘                    └─→ Agents
```

### Engine Input
- `device_id` (which device it came from)
- `chunk` (raw transcript text)
- `timestamp` (when it was said)
- Optional future: `location`, `voice_fingerprint`

### Engine Responsibilities
1. Aggregate chunks from all devices in time window (e.g., 5 minutes)
2. Detect similarity/overlap between chunks (same conversation from multiple devices)
3. Deduplicate before writing to brain
4. Extract insights (topics, decisions, tasks, facts) - reuses existing extraction prompts
5. Write unified, deduplicated knowledge to brain
6. Trigger Gardener synthesis

### Key Decisions
1. **Raw chunks preserved** - chunks table never deleted, serves as backup for re-processing
2. **Org isolation** - each org has isolated Engine runs, not one global engine
3. **Knowledge graph preserved** - Engine writes to Neo4j (Topics, Decisions, Facts, etc.), just without Recording node
4. **Gardener preserved** - already source-agnostic, just changes trigger from `on_extraction_complete(recording_id)` to `on_engine_cycle_complete(org_id)`

---

## Complete Feature Inventory

Based on comprehensive /jay scan:

### Backend Services
| Service | Recording Dependent? | Status After Rebuild |
|---------|---------------------|---------------------|
| TranscriptionService | Yes (feeds recordings) | Modified - feeds chunks |
| ExtractionService | Orchestration only | Preserved - prompts reused |
| KnowledgeGardener | No | Preserved unchanged |
| KnowledgeGraphService | No | Preserved - remove Recording node |
| RetrievalService | No | Preserved unchanged |
| ChatService | No | Preserved unchanged |
| EmbeddingService | No | Preserved unchanged |
| AgentabilityService | No | Preserved unchanged |
| TaskExecutorService | No | Preserved unchanged |
| NotionImportService | Creates recordings | Modified - creates chunks |
| NewsFeedService | No | Preserved unchanged |
| TopicService | No | Preserved unchanged |

### API Endpoints
- **Removed**: `/api/recordings/*`, `/ws/record/{recording_id}`
- **Added**: `/api/chunks`, `/api/engine/trigger`, `/api/engine/status`
- **Preserved**: `/api/brain/*`, `/api/chat/*`, `/api/search/*`, `/api/tasks/*`, etc.

### Frontend Components
- **Removed**: RecordingSidebar, DetailPanel (transcript viewer)
- **Preserved**: OrgDashboard, ChatPanel, DecisionLog, TopicSidebar, NewsFeed, SearchBar, TaskExecutionPanel

---

## Implementation Plan

### Phase 1: New Data Model
1. Create `chunks` table (org_id, device_id, text, timestamp, processed)
2. Create chunk ingestion endpoint `/api/chunks`
3. Mac client sends chunks alongside recordings (parallel)

### Phase 2: Engine Service
1. Build Engine class with `process_window(org_id, window_minutes)`
2. Implement similarity detection (embedding-based or LLM-based)
3. Connect to existing extraction prompts
4. Create `_sync_to_brain()` without recording_id

### Phase 3: Remove Recording Node
1. Modify `_sync_to_knowledge_graph()` → `_sync_to_brain()`
2. Update Neo4j queries to traverse without Recording node
3. Remove recording_id FKs from Supabase tables

### Phase 4: Dashboard Cutover
1. Remove RecordingSidebar from frontend
2. Update APIs to query brain only
3. Remove recording-based endpoints

### Phase 5: Cleanup
1. Deprecate old recording flow
2. Archive existing recordings data
3. Remove recording-related code

---

## Conversation Summary

The conversation covered:
1. Initial analysis of meeting transcript proposing the architecture shift
2. User pushback that my "refactor" proposal was too incremental - the meeting vision is MORE fundamental
3. Re-analysis confirming: this is a REBUILD, not refactor
4. Decision to rewire in current context (vs handover to new agent)
5. Detailed data flow explanation with user confirmation
6. Final clarifications on:
   - Raw transcript backup (preserved in chunks table)
   - Org isolation (each org has isolated Engine runs)
   - Knowledge graph (Engine writes to Neo4j, just no Recording node)
   - Gardener (preserved unchanged, trigger changes)
7. Comprehensive feature scan to ensure nothing dropped

---

# PROMPT FOR ANOTHER CLAUDE CODE AGENT

## Feature: Transcript-Driven Architecture Changes

You are a Claude Code agent that will automate what was done manually in the conversation above.

### Your Task

Given a raw meeting transcript, you will:
1. Analyze the transcript to extract architectural decisions and changes proposed
2. Cross-reference with the existing /jay codebase
3. Generate and execute code changes autonomously to implement the proposed architecture

### Input You Will Receive

1. A meeting transcript file (RTF or text)
2. Access to the /jay codebase

### Process You Should Follow

1. **Parse the transcript** - Extract:
   - Key architectural decisions (what's being changed)
   - Technical requirements (how it should work)
   - Data flow changes (before/after)
   - Component changes (what's added/removed/modified)

2. **Analyze existing codebase** - For each proposed change:
   - Find affected files using Grep/Glob
   - Understand current implementation
   - Identify dependencies that need updating

3. **Generate change plan** - Create a structured plan:
   - Files to create
   - Files to modify (with specific changes)
   - Files to delete
   - Migration steps
   - Verification criteria

4. **Execute changes** - Implement the plan:
   - Create new files/services
   - Modify existing code
   - Update imports/dependencies
   - Run tests if available

5. **Document** - Create/update documentation:
   - Architecture docs under /docs
   - Update CLAUDE.md if needed
   - Migration guide if applicable

### Key Files in /jay to Understand

- `jay/backend/src/services/extraction.py` - Current extraction pipeline
- `jay/backend/src/services/gardener.py` - Gardener service (2299 lines)
- `jay/backend/src/services/knowledge_graph.py` - Neo4j operations
- `jay/backend/src/models/company_state.py` - CompanyState model
- `jay/clients/web-dashboard/src/components/` - Frontend components

### Example: What the Manual Process Looked Like

1. User provided transcript at `/docs/meeting transcript.rtf`
2. Agent read transcript, extracted key quotes about killing "recording" concept
3. Agent scanned /jay codebase to find 187 recording_id occurrences
4. Agent identified reusable vs rewrite components
5. Agent proposed V2 architecture with Engine as central concept
6. User refined through Q&A
7. Agent documented final architecture in `/docs/v2-engine-architecture.md`

### Your Goal

Automate steps 1-6 above. Given any meeting transcript about architecture changes, produce a comprehensive plan and execute it.

### Important Constraints

- **Preserve working features** - Scan all features before making changes
- **Org isolation** - Any new processing must be scoped by org_id
- **Raw data preservation** - Never delete source data, always keep for re-processing
- **Gardener compatibility** - Gardener is source-agnostic, preserve its role
- **Knowledge graph** - Neo4j structure should be preserved (minus Recording if applicable)

### Verification Checklist

After making changes, verify:
- [ ] All existing tests pass (if any)
- [ ] No features were accidentally removed
- [ ] Data flow is clear and documented
- [ ] API endpoints are updated/documented
- [ ] Frontend components updated if needed
- [ ] Migration path is clear

---

## Reference Documents

- This conversation: `/docs/engine-rebuild-conversation.md`
- Meeting transcript: `/docs/meeting transcript.rtf`
- Target architecture (once created): `/docs/v2-engine-architecture.md`
- Feature inventory: From Explore agent scan in this conversation
