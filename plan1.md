# Intelligence Hub - Complete Architecture Plan

> Meeting-first code suggestions, enriched by accumulated company brain.

---

## Core Principle: MEETING-FIRST, BRAIN-ENRICHES

**The single meeting is always the primary driver. The brain enriches, it does not drive.**

| Aspect | Ambient | Intelligence Hub |
|--------|---------|------------------|
| **Primary driver** | Brain (accumulated context) | Single meeting transcript |
| **Suggestions come from** | Overall company themes/patterns | Specific meeting tasks |
| **Brain role** | The source of suggestions | Enrichment layer for suggestions |
| **User focus** | Dashboard of themes/tensions | Interact with specific meeting |
| **When suggestions appear** | When brain detects patterns | When user processes a meeting |

---

## The Flow

1. **Meeting comes in** - Real-time transcription or paste
2. **Red Box processes** - Dedup, conversation detection, extraction
3. **Brain updates in background** - Gardener synthesizes themes/tensions
4. **User interacts with THIS MEETING** - Primary UI is the meeting view
5. **User selects tasks** - Chooses which to become code prompts
6. **Prompts generated** - Based on meeting, ENRICHED by brain context
7. **Execute in worktree** - Claude Code runs in isolation
8. **Approve via app** - Merge to main only through app

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                     MEETING COMES IN (PRIMARY)                               │
│                                                                              │
│   ┌─────────────┐   ┌─────────────┐                                          │
│   │  WebSocket  │   │   Paste     │   User brings a meeting transcript       │
│   │  Real-time  │   │  Transcript │   THIS MEETING = THE MAIN CHARACTER      │
│   │   Audio     │   │             │                                          │
│   └──────┬──────┘   └──────┬──────┘                                          │
│          └─────────────────┘                                                 │
│                     │                                                        │
│           chunks table (append-only)                                         │
└─────────────────────────────────────────────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                     RED BOX ENGINE (Background Processing)                   │
│                                                                              │
│   Every 5 minutes:                                                           │
│   1. Fetch unprocessed chunks                                                │
│   2. Detect conversations (device + 5-min time proximity)                   │
│   3. Deduplicate multi-device overlap (0.85 similarity threshold)           │
│   4. Extract: decisions, tasks, insights, entities, implications            │
│   5. Write to Brain (NO recording_id - org-level only)                      │
│   6. Trigger Gardener synthesis                                             │
└─────────────────────────────────────────────────────────────────────────────┘
                      │
          ┌───────────┴───────────┐
          │                       │
          ▼                       ▼
┌───────────────────────┐   ┌─────────────────────────────────────────────────┐
│  BRAIN (Background)   │   │        MEETING VIEW (Primary UI)                │
│                       │   │                                                  │
│  Gardener maintains:  │   │   User sees THIS MEETING:                       │
│  • Themes (active)    │   │   • Full transcript                             │
│  • Tensions (conflicts│   │   • Extracted decisions/tasks                   │
│  • Trajectory         │   │   • Detected project links                      │
│  • Source quality     │   │                                                  │
│  • Attention manifest │   │   User actions:                                 │
│                       │   │   • Review what was discussed                   │
│  (Enriches, not drives)│  │   • Select tasks → "Generate Prompt"            │
└───────────────────────┘   └─────────────────────────────────────────────────┘
          │                       │
          └───────────┬───────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│              PROMPT GENERATION (Meeting + Brain Enrichment)                  │
│                                                                              │
│   When user selects a task to generate prompt:                               │
│                                                                              │
│   PRIMARY INPUT:                                                             │
│   • Meeting transcript + extracted task                                      │
│   • This is THE MAIN CHARACTER                                               │
│                                                                              │
│   ENRICHMENT (from Brain):                                                   │
│   • Related past decisions ("We decided X in Dec")                          │
│   • Active themes ("Team focused on Q1 launch")                             │
│   • Known tensions ("Scope vs timeline debate")                             │
│                                                                              │
│   PROJECT CONTEXT:                                                           │
│   • README, structure, patterns from linked codebase                        │
│                                                                              │
│   OUTPUT:                                                                    │
│   • .claude/suggestions/{id}.md in project directory                        │
│   • Full prompt for Claude Code                                             │
└─────────────────────────────────────────────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           WORKTREE EXECUTION                                 │
│                                                                              │
│   • Each suggestion runs in isolated git worktree                           │
│   • Claude Code reads .claude/suggestions/{id}.md                           │
│   • Implements in worktree (safe sandbox)                                   │
│   • User reviews diff in app                                                │
│   • Approve → merge to main (ONLY through app)                              │
└─────────────────────────────────────────────────────────────────────────────┘

```

---

## Core Intelligence Layer (from Ambient Jay)

### 1. Red Box Engine (`services/engine.py`)

The unified chunk processing pipeline that runs every 5 minutes.

**Constants:**
```python
SIMILARITY_THRESHOLD = 0.85      # For text deduplication
TIME_PROXIMITY_MINUTES = 5       # For conversation grouping
DEFAULT_WINDOW_MINUTES = 5       # Processing window size
```

**Main Flow - `process_window()`:**
```
1. Fetch unprocessed chunks from window
2. detect_conversations() - Group by device + time proximity
3. merge_chunks() - Deduplicate overlapping text across devices
4. extract() - Run Claude Haiku extraction
5. _sync_to_brain() - Write to DB (NO recording_id - org-level only)
6. on_engine_cycle_complete() - Trigger Gardener synthesis
```

**Conversation Detection Algorithm:**
```python
def detect_conversations(chunks: list[Chunk]) -> list[Conversation]:
    """Group chunks by device_id + time proximity within TIME_PROXIMITY_MINUTES."""
    conversations = []
    for chunk in sorted(chunks, key=lambda c: c.timestamp):
        matched = False
        for conv in conversations:
            if (conv.device_id == chunk.device_id and
                abs((chunk.timestamp - conv.last_timestamp).minutes) < TIME_PROXIMITY_MINUTES):
                conv.add_chunk(chunk)
                matched = True
                break
        if not matched:
            conversations.append(Conversation(chunk))
    return conversations
```

**Multi-Device Deduplication:**
```python
def merge_chunks(conversations: list[Conversation]) -> list[MergedConversation]:
    """Deduplicate overlapping text using SequenceMatcher at SIMILARITY_THRESHOLD."""
    from difflib import SequenceMatcher

    merged = []
    for conv in conversations:
        text = conv.full_text
        is_duplicate = False
        for existing in merged:
            ratio = SequenceMatcher(None, text, existing.text).ratio()
            if ratio >= SIMILARITY_THRESHOLD:
                is_duplicate = True
                break
        if not is_duplicate:
            merged.append(conv)
    return merged
```

**Brain Sync - NO recording_id:**
```python
async def _sync_to_brain(extractions: Extractions):
    """Write to org brain without recording association."""
    for decision in extractions.decisions:
        await db.create_insight(
            org_id=org_context.get_org_id(),
            type="decision",
            title=decision.title,
            summary=decision.summary,
            # NO recording_id - org-level context only
        )
```

---

### 2. Gardener Synthesis (`services/gardener.py`)

The intelligence layer that maintains CompanyState and learns over time.

**CompanyState Model:**
```python
@dataclass
class CompanyState:
    themes: list[Theme]           # Active focus areas
    tensions: list[Tension]       # Detected conflicts
    trajectory: Trajectory        # Company direction
    attention_manifest: AttentionManifest  # What to watch for next
    source_quality: dict[str, SourceQualityProfile]  # Learned reliability
    synthesis_history: list[SynthesisEvent]  # Audit trail

@dataclass
class Theme:
    id: str
    label: str                    # e.g., "Q1 launch"
    summary: str
    evidence: list[str]           # Source chunk IDs
    confidence: float             # 0.0-1.0
    status: Literal["active", "emerging", "fading", "resolved"]

@dataclass
class Tension:
    id: str
    description: str              # e.g., "scope vs timeline"
    signals: list[str]            # Evidence
    severity: Literal["low", "medium", "high", "critical"]
    status: Literal["active", "monitoring", "resolved"]

@dataclass
class Trajectory:
    direction: Literal["accelerating", "steady", "pivoting", "decelerating", "uncertain"]
    confidence: float
    signals: list[str]

@dataclass
class AttentionManifest:
    watch_for: list[str]          # Topics to track
    tracking_tensions: list[str]  # Tensions being monitored
    deprioritize: list[str]       # Topics to ignore
    entities_of_interest: list[str]  # People, projects to follow
    blind_spots: list[str]        # Gaps in knowledge
```

**Synthesis Strategies:**
```python
async def synthesize(strategy: Literal["full", "incremental", "update"]):
    """
    full: Rebuild entire CompanyState from scratch (expensive, rare)
    incremental: Add new data to existing state (default)
    update: Quick refresh without LLM (fastest)
    """
```

**Attention Manifest Feedback Loop:**
```python
async def _update_attention_manifest(state: CompanyState, new_extractions: Extractions):
    """Direct extraction focus based on blind spots and signals."""
    manifest = state.attention_manifest

    # Add blind spots - topics mentioned but not understood
    for topic in new_extractions.topics:
        if topic.confidence < 0.5:
            manifest.blind_spots.append(topic.label)

    # Track high-severity tensions
    for tension in state.tensions:
        if tension.severity in ["high", "critical"]:
            manifest.tracking_tensions.append(tension.id)

    # Deprioritize resolved themes
    for theme in state.themes:
        if theme.status == "resolved":
            manifest.deprioritize.append(theme.label)
```

**Source Quality Learning:**
```python
async def update_source_quality(device_id: str, extraction_quality: float):
    """Bayesian-style learning with decay."""
    profile = state.source_quality.get(device_id, SourceQualityProfile())

    # Decay old observations
    DECAY_FACTOR = 0.95
    profile.observation_count *= DECAY_FACTOR

    # Add new observation
    profile.observation_count += 1
    profile.base_reliability = (
        profile.base_reliability * (profile.observation_count - 1) + extraction_quality
    ) / profile.observation_count
```

**Dashboard Generation (NO LLM - Deterministic):**
```python
def generate_dashboard(state: CompanyState) -> Dashboard:
    """Project CompanyState to dashboard without LLM calls."""
    return Dashboard(
        active_themes=[t for t in state.themes if t.status == "active"],
        top_tensions=sorted(state.tensions, key=lambda t: t.severity)[:3],
        trajectory=state.trajectory,
        recent_decisions=state.synthesis_history[-10:],
    )
```

---

### 3. Extraction Pipeline (`services/extraction.py`)

Claude Haiku extraction with chunking and deduplication.

**Constants:**
```python
EXTRACTION_CHUNK_SIZE = 200      # Segments per chunk
EXTRACTION_OVERLAP = 20          # Overlap for context continuity
MAX_TRANSCRIPT_CHARS = 50000     # Truncate beyond this
DEDUP_SIMILARITY_THRESHOLD = 0.85
MODEL = "claude-3-5-haiku-20241022"
```

**Extraction Prompt:**
```python
EXTRACTION_PROMPT = """Analyze this transcript segment and extract:

1. DECISIONS - Explicit choices made
   - title: Short description
   - summary: Context and rationale
   - confidence: high/medium/low

2. INSIGHTS - Implicit learnings
   - title: Key insight
   - summary: Supporting context

3. TASKS - Actionable items
   - title: What needs to be done
   - description: Details and context
   - suggested_prompt: If this relates to code, draft a prompt

4. TOPICS - Subjects discussed
   - label: Topic name
   - summary: Key points

5. ENTITIES - People, projects, tools mentioned
   - name: Entity name
   - type: person/project/tool/company
   - context: How they relate

Respond in JSON format."""
```

**Chunked Extraction for Long Transcripts:**
```python
async def extract(transcript: str, attention_manifest: AttentionManifest) -> Extractions:
    """Extract with chunking and attention bias."""
    segments = transcript.split("\n")

    if len(segments) <= EXTRACTION_CHUNK_SIZE:
        return await _extract_single(transcript, attention_manifest)

    # Chunk with overlap
    all_extractions = []
    for i in range(0, len(segments), EXTRACTION_CHUNK_SIZE - EXTRACTION_OVERLAP):
        chunk = "\n".join(segments[i:i + EXTRACTION_CHUNK_SIZE])
        extractions = await _extract_single(chunk, attention_manifest)
        all_extractions.append(extractions)

    # Merge and deduplicate
    return _deduplicate_extractions(all_extractions)

def _deduplicate_extractions(all_extractions: list[Extractions]) -> Extractions:
    """Deduplicate by title similarity at DEDUP_SIMILARITY_THRESHOLD."""
    seen_titles = set()
    merged = Extractions()

    for extractions in all_extractions:
        for decision in extractions.decisions:
            if not any(SequenceMatcher(None, decision.title, t).ratio() > DEDUP_SIMILARITY_THRESHOLD
                      for t in seen_titles):
                merged.decisions.append(decision)
                seen_titles.add(decision.title)
    # Repeat for insights, tasks, topics...
    return merged
```

**Attention Manifest Integration:**
```python
async def _extract_single(transcript: str, manifest: AttentionManifest) -> Extractions:
    """Bias extraction based on attention manifest."""
    prompt = EXTRACTION_PROMPT

    if manifest.watch_for:
        prompt += f"\n\nPay special attention to: {', '.join(manifest.watch_for)}"
    if manifest.blind_spots:
        prompt += f"\n\nTry to clarify these unclear topics: {', '.join(manifest.blind_spots)}"
    if manifest.deprioritize:
        prompt += f"\n\nYou can skip these resolved topics: {', '.join(manifest.deprioritize)}"
```

---

### 4. Codebase as Brain Source (NEW)

Codebases feed into the same brain as transcripts.

**On Project Add:**
```python
async def index_and_embed_project(project_path: str, project_id: str):
    """Index codebase and create embeddings for brain integration."""
    # 1. Index structure, README, key files
    index = await indexer.index_project(project_path)

    # 2. Create embeddings for cross-reference
    for concept in index.key_concepts:
        embedding = await embeddings.create(concept.description)
        await db.create_embedding(
            org_id=org_context.get_org_id(),
            source_type="codebase",
            source_id=project_id,
            content=concept.description,
            embedding=embedding,
        )

    # 3. Auto-create worktree for isolation
    worktree_service.create_base_worktree(project_path, project_id)
```

**Brain Cross-Reference:**
```python
async def match_task_to_projects(task: AgentTask) -> list[ProjectMatch]:
    """Find projects related to a task using embeddings + keywords."""
    # Embedding similarity
    task_embedding = await embeddings.create(task.description)
    matches = await db.match_embeddings(task_embedding, source_type="codebase")

    # Keyword matching
    linked_projects = await db.get_linked_projects(org_id)
    for project in linked_projects:
        if any(kw.lower() in task.title.lower() for kw in project.keywords):
            matches.append(ProjectMatch(project, confidence=0.9))

    return matches
```

---

### 5. Auto-Suggestion Generation (NEW)

When tasks match projects, auto-generate suggestions with full brain context.

**Trigger from Gardener:**
```python
async def on_engine_cycle_complete(extractions: Extractions):
    """Called after Engine processes chunks."""
    await synthesize(strategy="incremental")

    # Check for project matches
    for task in extractions.tasks:
        matches = await match_task_to_projects(task)
        for match in matches:
            if match.confidence > 0.7:
                await generate_suggestion(task, match.project)
```

**Suggestion Generation with Brain Context:**
```python
async def generate_suggestion(task: AgentTask, project: Project):
    """Generate suggestion using full brain context."""
    # 1. Fetch brain state
    state = await gardener.get_company_state()

    # 2. Fetch relevant context
    related_decisions = await db.get_decisions(
        org_id=org_context.get_org_id(),
        limit=10,
        relevance_to=task.description,
    )

    # 3. Fetch project context
    project_index = await indexer.index_project(project.path)

    # 4. Generate holistic plan
    plan = await llm.generate(
        model="claude-sonnet-4-20250514",
        prompt=SUGGESTION_PROMPT.format(
            task=task,
            themes=state.themes,
            tensions=state.tensions,
            related_decisions=related_decisions,
            project_readme=project_index.readme,
            project_structure=project_index.structure,
        )
    )

    # 5. Create suggestion record
    suggestion = await db.create_suggestion(
        org_id=org_context.get_org_id(),
        project_id=project.id,
        task_id=task.id,
        title=plan.title,
        summary=plan.summary,
        plan=plan.full_plan,
        brain_context={
            "themes": [t.label for t in state.themes],
            "tensions": [t.description for t in state.tensions],
            "related_decisions": [d.title for d in related_decisions],
        },
    )

    # 6. Generate .claude/suggestions/ file
    await write_suggestion_file(suggestion, project)
```

---

### 6. IDE Integration - .claude/suggestions/

Auto-create folders with agent instructions for Claude Code.

**Folder Structure:**
```
project/
└── .claude/
    └── suggestions/
        ├── index.md              # Overview of pending suggestions
        └── {suggestion-id}.md    # Full context + prompt
```

**Suggestion File Template:**
```markdown
# {title}

> Auto-generated by Intelligence Hub | {timestamp}

## Brain Context

**Active Themes:**
{themes}

**Relevant Decisions:**
{decisions}

**Known Tensions:**
{tensions}

## Task Origin

This suggestion was triggered by:
> "{original_transcript_excerpt}"

## Project Context

**README Summary:**
{readme_summary}

**Key Files:**
{key_files}

## Implementation Plan

{detailed_plan}

## Claude Code Instructions

Execute this plan in the worktree at `{worktree_path}`.

When complete, commit with message: "feat: {commit_message}"

---
*Suggestion ID: {id} | Approve/reject at: {app_url}/suggestions/{id}*
```

**Index File:**
```markdown
# Pending Suggestions

| ID | Title | Status | Created |
|----|-------|--------|---------|
{suggestion_rows}

---
*Last updated: {timestamp}*
```

---

### 7. Worktree & Merger Flow

**Auto-Worktree on Project Add:**
```python
async def add_project(project: ProjectCreate):
    """Add project with auto-worktree setup."""
    # 1. Clone if GitHub URL
    if is_github_url(project.path):
        local_path = await clone_github_repo(project.path)
    else:
        local_path = project.path

    # 2. Ensure git initialized with at least one commit
    worktree_service._ensure_has_commits(local_path)

    # 3. Create base worktree for suggestions
    worktree_info = worktree_service.create_worktree(
        project_path=local_path,
        suggestion_id="base",  # Base worktree
        branch_name="suggestions-base",
    )

    # 4. Save project
    return await db.create_project(
        org_id=org_context.get_org_id(),
        name=project.name,
        path=str(local_path),
        worktree_base=worktree_info["path"],
    )
```

**Merger Only Through App:**
```python
@router.post("/suggestions/{id}/approve")
async def approve_suggestion(id: str, auth: Auth = Depends(get_auth)):
    """Merge suggestion - ONLY via app, no direct git merge."""
    suggestion = await db.get_suggestion(id)
    if not suggestion:
        raise HTTPException(404, "Suggestion not found")

    # 1. Verify worktree has changes
    diff = worktree_service.get_diff(suggestion.project_path, suggestion.id)
    if not diff["files_changed"]:
        raise HTTPException(400, "No changes to merge")

    # 2. Merge to main
    result = worktree_service.merge_to_main(
        project_path=suggestion.project_path,
        suggestion_id=suggestion.id,
    )

    # 3. Update status
    await db.update_suggestion(id, status="merged")

    # 4. Clean up worktree
    worktree_service.remove_worktree(
        suggestion.project_path, suggestion.id, delete_branch=True
    )

    # 5. Update suggestion file
    await update_suggestion_file(suggestion, status="merged")

    return {"merged": True, "commit_sha": result["commit_sha"]}
```

---

## What to Cherry-Pick from Ambient Jay

### Backend Services (MUST HAVE)

| Service | Source | Purpose |
|---------|--------|---------|
| **KnowledgeGardener** | `services/gardener.py` | Core intelligence - synthesis, themes, tensions |
| **CompanyState** | `models/company_state.py` | Persistent brain state model |
| **ExtractionService** | `services/extraction.py` | Claude Haiku extraction pipeline |
| **EmbeddingService** | `services/embeddings.py` | Vector embeddings for similarity |
| **RetrievalService** | `services/retrieval.py` | Hybrid search (graph + vector) |
| **Engine** | `services/engine.py` | Unified chunk processing |
| **OrgContext** | `context/org_context.py` | Multi-tenant isolation |

### Database Schema (MUST HAVE)

| Table | Purpose |
|-------|---------|
| `organizations` | Multi-tenant orgs with invite codes |
| `organization_members` | User-org relationships with roles |
| `chunks` | Raw transcript fragments (append-only) |
| `insights` | Extracted decisions/insights (org-scoped) |
| `agent_tasks` | Actionable tasks (org-scoped) |
| `company_state` | Serialized CompanyState per org |
| `gardener_events` | Event queue for gardener processing |
| `topics` | Topic tracking |
| `embeddings` | Vector store for similarity search |

### Frontend Patterns (MUST HAVE)

| Pattern | Source | Purpose |
|---------|--------|---------|
| **AuthContext** | `contexts/AuthContext.tsx` | Supabase auth + org membership |
| **AppContext** | `contexts/AppContext.tsx` | Global UI state |
| **ApiClient** | `lib/api.ts` | Type-safe API calls |
| **WebSocket** | `hooks/useApi.ts` | Real-time transcription |
| **Streaming** | `hooks/useApi.ts` | SSE for chat/long operations |

---

## Database Schema (Complete)

```sql
-- Enable extensions
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- ============ AUTH & ORGS ============

CREATE TABLE organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    invite_code TEXT UNIQUE NOT NULL DEFAULT encode(gen_random_bytes(6), 'hex'),
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE organization_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member')),
    display_name TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE(organization_id, user_id)
);

-- ============ INGESTION ============

CREATE TABLE chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    device_id UUID NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'real_time',
    timestamp TIMESTAMPTZ NOT NULL,
    text TEXT NOT NULL,
    processed BOOLEAN DEFAULT FALSE,
    conversation_id UUID,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_chunks_unprocessed ON chunks(org_id, processed, timestamp) WHERE processed = FALSE;

-- ============ BRAIN ============

CREATE TABLE company_state (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID UNIQUE NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    state JSONB NOT NULL,  -- Full CompanyState serialization
    updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE insights (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('decision', 'insight', 'topic')),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    confidence TEXT DEFAULT 'medium' CHECK (confidence IN ('high', 'medium', 'low')),
    source_chunk_ids UUID[],
    timestamp TIMESTAMPTZ DEFAULT now(),
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE agent_tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    suggested_prompt TEXT,
    source_chunk_ids UUID[],
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'rejected')),
    suggested_project_id UUID REFERENCES projects(id),
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE gardener_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    summary TEXT,
    metadata JSONB,
    processed BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_gardener_events_unprocessed ON gardener_events(org_id) WHERE processed = FALSE;

-- ============ PROJECTS & LINKS ============

CREATE TABLE projects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    repo_url TEXT,
    description TEXT,
    indexed_at TIMESTAMPTZ,
    index_data JSONB,  -- Cached ProjectIndex
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE org_project_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    auto_suggest BOOLEAN DEFAULT TRUE,
    keywords TEXT[],
    created_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE(org_id, project_id)
);

-- ============ SUGGESTIONS & EXECUTION ============

CREATE TABLE suggestions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id UUID REFERENCES agent_tasks(id),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    plan TEXT NOT NULL,
    change_type TEXT NOT NULL,
    affected_areas TEXT[],
    brain_context JSONB,  -- Snapshot of relevant brain state
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'ready', 'merged', 'rejected')),
    branch_name TEXT,
    worktree_path TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    suggestion_id UUID NOT NULL REFERENCES suggestions(id) ON DELETE CASCADE,
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    logs TEXT,
    commit_sha TEXT,
    error_message TEXT,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- ============ EMBEDDINGS ============

CREATE TABLE embeddings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL,  -- 'insight', 'task', 'codebase', 'chunk'
    source_id UUID NOT NULL,
    content TEXT NOT NULL,
    embedding VECTOR(1536) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_embeddings_vector ON embeddings USING hnsw (embedding vector_cosine_ops);

-- ============ RPC FUNCTIONS ============

CREATE OR REPLACE FUNCTION get_user_organization(p_user_id UUID)
RETURNS TABLE (org_id UUID, org_name TEXT, role TEXT, display_name TEXT)
LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN
    RETURN QUERY
    SELECT o.id, o.name, om.role, om.display_name
    FROM organization_members om
    JOIN organizations o ON o.id = om.organization_id
    WHERE om.user_id = p_user_id
    LIMIT 1;
END;
$$;

CREATE OR REPLACE FUNCTION join_organization_by_invite(
    p_user_id UUID, p_invite_code TEXT, p_display_name TEXT DEFAULT NULL
)
RETURNS TABLE (org_id UUID, org_name TEXT, success BOOLEAN)
LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE v_org_id UUID; v_org_name TEXT;
BEGIN
    SELECT id, name INTO v_org_id, v_org_name FROM organizations WHERE invite_code = p_invite_code;
    IF v_org_id IS NULL THEN RETURN QUERY SELECT NULL::UUID, NULL::TEXT, FALSE; RETURN; END IF;
    IF EXISTS (SELECT 1 FROM organization_members WHERE user_id = p_user_id AND organization_id = v_org_id) THEN
        RETURN QUERY SELECT v_org_id, v_org_name, TRUE; RETURN;
    END IF;
    INSERT INTO organization_members (organization_id, user_id, role, display_name)
    VALUES (v_org_id, p_user_id, 'member', p_display_name);
    RETURN QUERY SELECT v_org_id, v_org_name, TRUE;
END;
$$;

CREATE OR REPLACE FUNCTION match_embeddings_by_org(
    query_embedding VECTOR(1536), p_org_id UUID, match_threshold FLOAT, match_count INT
)
RETURNS TABLE (id UUID, source_type TEXT, source_id UUID, content TEXT, similarity FLOAT)
LANGUAGE plpgsql AS $$
BEGIN
    RETURN QUERY
    SELECT e.id, e.source_type, e.source_id, e.content,
           1 - (e.embedding <=> query_embedding) AS similarity
    FROM embeddings e
    WHERE e.org_id = p_org_id AND 1 - (e.embedding <=> query_embedding) > match_threshold
    ORDER BY e.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;
```

---

## API Endpoints

### Auth
```
GET  /api/auth/me                          # Current user + org
POST /api/auth/organizations               # Create org
POST /api/auth/join                        # Join org by invite
GET  /api/auth/organizations/{id}/members  # List members
POST /api/auth/organizations/{id}/regenerate-invite
```

### Brain
```
GET  /api/brain/state                      # Full CompanyState
GET  /api/brain/dashboard                  # AI-generated dashboard
GET  /api/brain/digest                     # Weekly digest
POST /api/brain/synthesize                 # Manual synthesis
GET  /api/brain/themes                     # Active themes
GET  /api/brain/tensions                   # Active tensions
GET  /api/brain/decisions                  # Decision history
```

### Projects
```
GET  /api/projects                         # List projects
POST /api/projects                         # Add project (local or GitHub)
POST /api/projects/{id}/link               # Link to org with keywords
POST /api/projects/{id}/reindex            # Re-index codebase
```

### Suggestions
```
GET  /api/suggestions                      # List suggestions
GET  /api/suggestions/{id}                 # Details
GET  /api/suggestions/{id}/diff            # Diff preview
POST /api/suggestions/{id}/execute         # Start Claude Code
POST /api/suggestions/{id}/approve         # Merge to main
POST /api/suggestions/{id}/reject          # Reject
```

### Transcription
```
WS   /ws/transcribe                        # Real-time audio stream
POST /api/transcripts/paste                # Manual paste (fallback)
GET  /api/engine/status                    # Engine status
POST /api/engine/process                   # Manual trigger
```

---

## Frontend Structure (Next.js) - MEETING-CENTRIC

The UI is organized around individual meetings, not the brain dashboard.

```
frontend/
├── app/
│   ├── layout.tsx              # Root with AuthProvider
│   ├── page.tsx                # Meetings list (PRIMARY VIEW)
│   ├── login/page.tsx          # Auth screens
│   ├── meetings/
│   │   └── [id]/page.tsx       # Single meeting view (THE MAIN UI)
│   ├── projects/page.tsx       # Linked projects management
│   ├── suggestions/page.tsx    # All suggestions across projects
│   └── globals.css             # Klein blue theme
├── components/
│   ├── MeetingsList.tsx        # List of processed meetings (PRIMARY)
│   ├── MeetingView.tsx         # Single meeting: transcript + tasks
│   ├── TaskCard.tsx            # Task with "Generate Prompt" button
│   ├── TranscriptViewer.tsx    # Full transcript display
│   ├── ProjectsList.tsx        # Linked projects with keywords
│   ├── SuggestionsList.tsx     # Pending suggestions
│   ├── SuggestionCard.tsx      # Individual suggestion with diff
│   ├── DiffViewer.tsx          # Code diff modal
│   ├── BrainContext.tsx        # Sidebar: themes/tensions (SECONDARY)
│   ├── RecordingToggle.tsx     # Start/stop recording
│   └── TeamSettings.tsx        # Org management, invite
├── contexts/
│   ├── AuthContext.tsx         # Supabase auth + org
│   └── AppContext.tsx          # Global state
├── hooks/
│   ├── useApi.ts               # API + WebSocket
│   ├── useMeeting.ts           # Single meeting data
│   └── useBrain.ts             # Brain context (for enrichment)
└── lib/
    ├── api.ts                  # API client
    └── supabase.ts             # Supabase client
```

### Key UI Flows

**1. Primary Flow (Meeting → Prompt):**
```
Meetings List → Click Meeting → See Transcript + Tasks →
  → Click "Generate Prompt" on Task → See Suggestion →
  → Click "Execute" → Review Diff → Approve/Reject
```

**2. Brain Context (Sidebar, not primary):**
- Small panel showing active themes/tensions
- Visible when viewing meeting or suggestion
- Provides enrichment context, not navigation

**3. Projects (Setup):**
- Link codebases to org
- Set keywords for auto-matching
- Auto-worktree created on add

### Design System
```css
:root {
  --bg: #ffffff;
  --text: #09090b;
  --text-muted: #71717a;
  --border: rgba(0, 0, 0, 0.08);
  --accent: #002FA7;          /* Klein Blue */
  --accent-hover: #0024c2;
  --accent-light: rgba(0, 47, 167, 0.08);
  --success: #059669;
  --error: #dc2626;
}
```

**Minimal, clean, meeting-focused. Brain is sidebar context, not the main event.**

---

## Implementation Phases

### Phase 1: Database & Auth Foundation
**Files to create/modify:**
- `supabase/migrations/001_auth_orgs.sql`
- `src/context/org_context.py`
- `src/middleware/auth.py`
- `src/api/auth.py`

**Tasks:**
1. Create SQL migration with `organizations`, `organization_members` tables
2. Port `OrgContext` from Ambient (Python contextvars for request-scoped org_id)
3. Create JWT validation middleware using Supabase auth
4. Create auth API endpoints (sign up, create org, join by invite)
5. Add RLS policies for org isolation
6. Update existing APIs to use `Depends(get_auth)`

---

### Phase 2: Brain Infrastructure
**Files to create/modify:**
- `supabase/migrations/002_brain.sql`
- `src/models/company_state.py`
- `src/services/engine.py` (modify existing)
- `src/services/extraction.py`
- `src/services/gardener.py`
- `src/api/brain.py`

**Tasks:**
1. Create SQL migration: `company_state`, `insights`, `agent_tasks`, `gardener_events`, `embeddings`
2. Port `CompanyState` model with Theme, Tension, Trajectory, AttentionManifest
3. Modify `Engine` to:
   - Add conversation detection (group by device + time proximity)
   - Add multi-device deduplication (SequenceMatcher at 0.85)
   - Call `_sync_to_brain()` without recording_id
   - Trigger `gardener.on_engine_cycle_complete()`
4. Port extraction pipeline with chunking (200 segments, 20 overlap)
5. Port `KnowledgeGardener` with:
   - `synthesize()` (full/incremental/update strategies)
   - `_update_attention_manifest()` feedback loop
   - `update_source_quality()` Bayesian learning
   - `generate_dashboard()` (deterministic, no LLM)
6. Create brain API endpoints (state, themes, tensions, dashboard)

---

### Phase 3: Codebase as Brain Source
**Files to create/modify:**
- `supabase/migrations/003_project_links.sql`
- `src/services/indexer.py` (modify)
- `src/api/projects.py` (modify)

**Tasks:**
1. Add `org_project_links` table with keywords
2. Enhance `IndexerService.index_project()` to:
   - Extract key concepts from README, structure, docs
   - Create embeddings for each concept (`source_type='codebase'`)
3. Add project linking endpoint with keywords
4. Implement `match_task_to_projects()` using embedding similarity + keyword match
5. Auto-create worktree when project is added (`_ensure_has_commits()` already done)
6. Index codebase as brain source alongside transcripts

---

### Phase 4: Auto-Suggestion Pipeline
**Files to create/modify:**
- `src/services/suggestion.py` (modify)
- `src/services/gardener.py` (add trigger)
- `src/services/ide_integration.py` (new)

**Tasks:**
1. Add `on_engine_cycle_complete()` trigger in Gardener:
   - Check new tasks against linked projects
   - Auto-generate suggestions if match confidence > 0.7
2. Enhance suggestion generation with brain context:
   - Include active themes, tensions, related decisions
   - Include project README, structure, patterns
3. Create `IDEIntegrationService`:
   - Generate `.claude/suggestions/` folder structure
   - Write `index.md` with suggestion overview
   - Write `{suggestion-id}.md` with full context + prompt
4. Add WebSocket notifications for new suggestions

---

### Phase 5: Merger Flow (App-Only)
**Files to create/modify:**
- `src/api/suggestions.py` (modify)
- `src/services/worktree.py` (already done)

**Tasks:**
1. Ensure no direct git merge - all merges via `/suggestions/{id}/approve`
2. Add pre-merge validation (worktree has changes, no conflicts)
3. After merge:
   - Update suggestion status to 'merged'
   - Clean up worktree and branch
   - Update `.claude/suggestions/` files
4. Add reject endpoint with cleanup

---

### Phase 6: Frontend (Next.js) - MEETING-CENTRIC
**Files to create:**
```
frontend/
├── app/
│   ├── layout.tsx              # Root with AuthProvider
│   ├── page.tsx                # Meetings list (PRIMARY)
│   ├── login/page.tsx          # Auth screens
│   ├── meetings/
│   │   └── [id]/page.tsx       # Single meeting view (MAIN UI)
│   ├── projects/page.tsx       # Project management
│   ├── suggestions/page.tsx    # All suggestions
│   └── globals.css             # Klein blue theme
├── components/
│   ├── MeetingsList.tsx        # List of processed meetings
│   ├── MeetingView.tsx         # Transcript + extracted tasks
│   ├── TaskCard.tsx            # Task with "Generate Prompt" button
│   ├── TranscriptViewer.tsx    # Full transcript display
│   ├── BrainContext.tsx        # Sidebar: themes/tensions (secondary)
│   ├── ProjectsList.tsx        # Linked projects with keywords
│   ├── SuggestionsList.tsx     # Pending/merged suggestions
│   ├── SuggestionCard.tsx      # Individual suggestion with diff
│   ├── DiffViewer.tsx          # Code diff modal
│   ├── RecordingToggle.tsx     # Start/stop real-time recording
│   └── TeamSettings.tsx        # Org management, invite
├── contexts/
│   ├── AuthContext.tsx         # Supabase auth + org
│   └── AppContext.tsx          # Global UI state
├── hooks/
│   ├── useApi.ts               # API + WebSocket
│   ├── useMeeting.ts           # Single meeting data + tasks
│   └── useBrain.ts             # Brain context for enrichment
└── lib/
    ├── api.ts                  # Type-safe API client
    └── supabase.ts             # Supabase client
```

**Tasks (Meeting-First):**
1. Set up Next.js 14 with App Router + Tailwind
2. Port `AuthContext` from Ambient (Supabase auth, org membership)
3. Build **meetings list** as primary landing page
4. Build **single meeting view** (transcript + extracted tasks)
5. Add "Generate Prompt" button on tasks → creates suggestion
6. Build brain context sidebar (themes, tensions - secondary, not primary)
7. Implement projects view: add/link projects, set keywords
8. Implement suggestions view: pending list, approve/reject, diff preview
9. Add WebSocket for real-time updates
10. Add recording toggle for real-time transcription

---

### Phase 7: Deployment
**Files to create:**
- `Dockerfile`
- `railway.toml`
- `frontend/Dockerfile`
- `.env.example`

**Tasks:**
1. Create Dockerfile for FastAPI backend
2. Create Dockerfile for Next.js frontend
3. Configure railway.toml with services
4. Set up environment variables:
   - `SUPABASE_URL`, `SUPABASE_KEY`
   - `ANTHROPIC_API_KEY`
   - `OPENAI_API_KEY` (for embeddings)
5. Deploy to Railway
6. Test end-to-end flow
7. Share URL

---

## Critical File Paths

**Backend (existing to modify):**
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/services/engine.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/services/suggestion.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/services/worktree.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/api/projects.py`

**Backend (new to create):**
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/models/company_state.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/services/gardener.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/services/extraction.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/services/ide_integration.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/context/org_context.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/middleware/auth.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/api/auth.py`
- `/Users/jarikfoth/Desktop/herlabs_autonomous_codebase_v1/src/api/brain.py`

**Reference (Ambient Jay):**
- `/Users/jarikfoth/Desktop/ambient-dev/jay/backend/src/services/engine.py`
- `/Users/jarikfoth/Desktop/ambient-dev/jay/backend/src/services/gardener.py`
- `/Users/jarikfoth/Desktop/ambient-dev/jay/backend/src/services/extraction.py`
- `/Users/jarikfoth/Desktop/ambient-dev/jay/backend/src/models/company_state.py`
- `/Users/jarikfoth/Desktop/ambient-dev/jay/backend/src/context/org_context.py`

---

## Verification Checklist

### Auth & Orgs
- [ ] User can sign up with email
- [ ] User can create new organization
- [ ] User can invite teammates via invite code
- [ ] Users see only their org's data (RLS enforced)

### Brain Intelligence
- [ ] Real-time recording creates chunks in database
- [ ] Engine processes chunks every 5 minutes
- [ ] Conversation detection groups by device + time
- [ ] Multi-device overlap deduplicated at 0.85 threshold
- [ ] Extraction produces decisions, tasks, insights, topics
- [ ] Gardener synthesizes themes from decisions
- [ ] Gardener detects tensions between themes
- [ ] Attention manifest directs future extraction focus
- [ ] Source quality learned per device over time
- [ ] Dashboard renders without LLM (deterministic)

### Codebase Integration
- [ ] Projects can be added (local path or GitHub URL)
- [ ] Auto-worktree created on project add
- [ ] Project indexed with key concepts embedded
- [ ] Keywords configurable per project link
- [ ] Tasks matched to projects via embedding + keywords

### Auto-Suggestions
- [ ] Matching tasks auto-trigger suggestion generation
- [ ] Suggestions include brain context (themes, decisions, tensions)
- [ ] Suggestions include project context (README, structure)
- [ ] `.claude/suggestions/` folder created in project
- [ ] `index.md` lists all pending suggestions
- [ ] `{id}.md` contains full prompt for Claude Code

### Merger Flow
- [ ] Merges only possible through app endpoint
- [ ] Pre-merge validates changes exist
- [ ] Merge creates commit on main branch
- [ ] Worktree cleaned up after merge
- [ ] Suggestion status updated to 'merged'
- [ ] Reject cleans up without merge

### Frontend (MEETING-CENTRIC)
- [ ] Login/signup flow works
- [ ] **Meetings list as primary landing page**
- [ ] **Single meeting view shows transcript + extracted tasks**
- [ ] **"Generate Prompt" button on tasks creates suggestion**
- [ ] Brain context sidebar shows themes/tensions (secondary)
- [ ] Projects list shows linked projects with keywords
- [ ] Suggestions list shows pending/merged
- [ ] Diff viewer shows changes before approve
- [ ] Recording toggle starts/stops transcription
- [ ] WebSocket pushes real-time updates

### Deployment
- [ ] Backend deploys on Railway
- [ ] Frontend deploys on Railway
- [ ] Environment variables configured
- [ ] End-to-end flow works in production
- [ ] URL shareable
