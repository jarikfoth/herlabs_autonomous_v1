# Intelligence Hub - Vision & Architecture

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

**Flow in this app:**
1. Meeting transcript comes in
2. Red Box processes (dedup, extraction)
3. Data feeds into brain (Gardener maintains)
4. **User interacts with THIS MEETING**
5. User selects tasks to generate code prompts
6. Prompts are based on meeting, **enriched by** brain context
7. Prompts become `.claude/suggestions/` files in project

The brain provides background (past decisions, themes, tensions) but the meeting is always the star.

---

## The Full Flow

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         MEETING COMES IN                                     │
│                                                                              │
│   • Real-time transcription (WebSocket + Deepgram)                          │
│   • Or paste/upload transcript                                               │
│   • This single meeting = THE MAIN CHARACTER                                │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                     RED BOX PROCESSING (from Ambient)                        │
│                                                                              │
│   • Conversation detection (group by device + 5-min time proximity)         │
│   • Multi-device deduplication (0.85 similarity threshold)                  │
│   • Extract: decisions, tasks, insights, topics, entities, implications     │
│   • Store in chunks table (append-only, processed=False initially)          │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                          ┌───────────┴───────────┐
                          │                       │
                          ▼                       ▼
┌─────────────────────────────────┐   ┌───────────────────────────────────────┐
│     BRAIN (Background)          │   │    MEETING VIEW (Primary UI)          │
│                                 │   │                                        │
│   Receives meeting data →       │   │    User sees THIS MEETING:             │
│   Gardener updates:             │   │    • Full transcript                   │
│   • Themes (active focus)       │   │    • Extracted decisions/tasks         │
│   • Tensions (conflicts)        │   │    • Detected project links            │
│   • Trajectory (direction)      │   │                                        │
│   • Source quality (learned)    │   │    User can:                           │
│   • Attention manifest          │   │    • Review what was discussed         │
│                                 │   │    • Select tasks to become prompts    │
│   (Gardener runs in background) │   │    • Generate code suggestions         │
└─────────────────────────────────┘   └───────────────────────────────────────┘
                          │                       │
                          └───────────┬───────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    PROMPT GENERATION (Meeting + Brain)                       │
│                                                                              │
│   INPUTS:                                                                    │
│   • Primary: Meeting transcript + extracted tasks (THE MAIN CHARACTER)       │
│   • Enrichment: Brain context (themes, decisions, tensions)                 │
│   • Project: README, structure, patterns from linked codebase               │
│                                                                              │
│   OUTPUT:                                                                    │
│   • .claude/suggestions/{id}.md files in project directory                  │
│   • Full prompt for Claude Code to execute in worktree                      │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                           IDE EXECUTION                                      │
│                                                                              │
│   • Claude Code reads .claude/suggestions/{id}.md                           │
│   • Executes in isolated worktree (safe sandbox)                            │
│   • User reviews diff in app                                                │
│   • Approve → merge to main (ONLY through app)                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Ambient Infrastructure We Use (Complete Details)

### 1. Ingestion Layer

**WebSocket Audio Ingestion:**
- Client sends binary audio (16-bit PCM, 16kHz)
- Server uses Deepgram for real-time transcription
- Returns JSON transcript chunks

**Key Constants:**
```python
KEEPALIVE_INTERVAL = 15        # seconds
SEGMENT_FLUSH_INTERVAL = 30    # seconds
MAX_SEGMENTS_IN_MEMORY = 50
SEGMENT_SAVE_MAX_RETRIES = 3
```

**Chunk Storage:**
```python
Chunk {
  id: UUID
  org_id: UUID              # Multi-tenant isolation
  device_id: UUID           # Which device captured this
  timestamp: datetime       # When spoken
  text: str                 # Transcribed text
  processed: bool = False   # Processed by Engine?
  created_at: datetime
}
```

**Device ID Generation:**
```python
device_id = uuid5(NAMESPACE_DNS, f"web.ambient.{user_id}")
```

---

### 2. Red Box Engine (Unified Processing)

The Engine runs every 5 minutes per org and processes all unprocessed chunks.

**Key Constants:**
```python
SIMILARITY_THRESHOLD = 0.85      # For text deduplication
TIME_PROXIMITY_MINUTES = 5       # For conversation grouping
DEFAULT_WINDOW_MINUTES = 5       # Processing window
```

**`process_window()` - Main Flow:**

```
Step 1: Fetch unprocessed chunks
  → Query: chunks WHERE org_id=X AND processed=False AND timestamp >= (now - 5 min)

Step 2: Conversation Detection
  → Group by device_id + time proximity (5 min window)
  → Result: Conversation { chunks[], device_ids[], time_range }

Step 3: Merge Chunks (Deduplication)
  → Sort by timestamp
  → Detect overlapping text at boundaries (min 20 chars)
  → Skip if similarity >= 0.85 (duplicate)
  → Join remaining into single text

Step 4: Extract via Claude Haiku
  → Augmented with attention manifest
  → Outputs: topics, decisions, insights, tasks, entities, implications

Step 5: Sync to Brain (NO recording_id - org-level only)
  → Create Decision/Topic/Insight nodes
  → Create Concept nodes for cross-topic tags
  → Create recording entry for UI

Step 6: Mark chunks as processed=True

Step 7: Trigger Gardener
  → gardener_service.on_engine_cycle_complete(org_id)
```

**Conversation Detection Algorithm:**
```python
For each device_id in chunks:
  Sort device's chunks by timestamp
  For each chunk:
    If time_diff from last <= TIME_PROXIMITY_MINUTES (5 min):
      Add to current conversation
    Else:
      Save current conversation
      Start new conversation
```

**Multi-Device Deduplication:**
```python
For each chunk in conversation:
  if similarity(chunk.text, last_text) >= 0.85:
    SKIP (duplicate from another device)
  elif overlap = find_overlap(last_text, chunk.text, min_chars=20):
    APPEND chunk.text[len(overlap):]  # Deduplicated portion only
  else:
    APPEND chunk.text  # New content
```

---

### 3. Extraction Pipeline (Claude Haiku)

**Configuration:**
```python
EXTRACTION_CHUNK_SIZE = 200      # Segments per chunk
EXTRACTION_OVERLAP = 20          # Overlap for context continuity
MAX_TRANSCRIPT_CHARS = 50000     # ~12K tokens
DEDUP_SIMILARITY_THRESHOLD = 0.85
MODEL = "claude-3-5-haiku-20241022"
```

**What Gets Extracted:**
```json
{
  "topics": [
    {
      "start_segment_id": "seg-001",
      "end_segment_id": "seg-015",
      "label": "Architecture Discussion"
    }
  ],
  "decisions": [
    {
      "title": "Use PostgreSQL for database",
      "summary": "Team decided to use PostgreSQL over MongoDB due to...",
      "confidence": "high|medium|low",
      "segment_ids": ["seg-002", "seg-003"]
    }
  ],
  "insights": [
    {
      "title": "Team concerned about timeline",
      "summary": "Multiple mentions of Q1 deadline pressure...",
      "type": "insight",
      "confidence": "medium",
      "segment_ids": [...]
    }
  ],
  "tasks": [
    {
      "title": "Add user authentication",
      "description": "Implement JWT-based auth flow",
      "suggested_prompt": "Add JWT authentication to the FastAPI backend...",
      "segment_ids": [...],
      "assignee": null|"person name"
    }
  ],
  "entities": {
    "people": ["Alice", "Bob"],
    "projects": ["ProjectX"],
    "dates": ["next quarter"]
  },
  "implications": [
    {
      "source": "PostgreSQL decision",
      "affects": ["deployment", "schema design"],
      "relationship": "blocks|enables|changes|informs",
      "segment_ids": [...]
    }
  ],
  "cross_topic_tags": ["scalability", "infrastructure"]
}
```

**Chunked Extraction (for long transcripts):**
```python
if len(segments) > 200:
  # Split into overlapping chunks
  for i in range(0, len(segments), 200 - 20):
    chunk = segments[i:i + 200]
    extract(chunk)
  # Merge results, deduplicate by title similarity >= 0.85
```

**Attention Manifest Augmentation:**
Before extraction, the system prompt includes:
```
CURRENT FOCUS (from company intelligence):
- Watch for: [top 5 active themes]
- Actively tracking: [3 critical tensions]
- Pay special attention to: [key people/projects]
- De-prioritize: [resolved themes]

SOURCE-SPECIFIC GUIDANCE (for this source type):
- This source excels at: [high-reliability categories]
- Be skeptical about: [low-reliability categories]
```

---

### 4. Gardener Synthesis (Brain Intelligence Layer)

The Gardener maintains `CompanyState` - the org's accumulated intelligence.

**CompanyState Structure:**
```python
CompanyState {
  # Current understanding
  active_themes: list[Theme]          # What company is focused on
  open_tensions: list[Tension]        # Conflicting signals
  trajectory: Trajectory              # accelerating|steady|pivoting|decelerating|uncertain

  # Entities
  key_people: dict[str, PersonContext]
  active_projects: dict[str, ProjectContext]

  # Temporal
  recent_shifts: list[Shift]          # What changed recently
  predictions: list[Prediction]       # What might happen

  # Meta
  confidence: float (0-1)
  synthesis_history: list[SynthesisEvent]
  meta_narrative: str                 # One-sentence summary

  # Attention
  attention_manifest: AttentionManifest

  # Crystallized knowledge
  facts: list[CompanyFact]

  # Learned reliability
  source_quality_profiles: dict[str, SourceQualityProfile]
}
```

**Theme Structure:**
```python
Theme {
  id: str
  label: str                          # e.g., "Q1 launch"
  summary: str
  evidence: list[str]                 # Recording/decision IDs
  first_detected: datetime
  last_reinforced: datetime
  confidence: float (0-1)
  related_tensions: list[str]
  status: "active"|"emerging"|"fading"|"resolved"
}
```

**Tension Structure:**
```python
Tension {
  id: str
  description: str                    # e.g., "scope vs timeline"
  signals: list[TensionSignal]        # Evidence
  severity: "low"|"medium"|"high"|"critical"
  status: "active"|"monitoring"|"resolved"
  first_detected: datetime
  related_themes: list[str]
  potential_resolution: str | None
}
```

**Attention Manifest:**
```python
AttentionManifest {
  watch_for: list[str]                # Topics to track
  tracking_tensions: list[str]        # Active tension IDs
  deprioritize: list[str]             # Topics to ignore
  entities_of_interest: list[str]     # People/projects to follow
  blind_spots: list[str]              # Gaps in knowledge
  source_guidance: dict[str, SourceGuidance]
}
```

**Synthesis Strategies:**
```python
# Incremental (default, fast): Update existing state with new data
# Full (periodic, deep): Rebuild state from scratch
# Reflection interval: Every 5 recordings
```

**Source Quality Learning (Bayesian):**
```python
decay_factor = 0.95
learning_rate = 0.1 * (decay_factor ^ min(signal_count, 50))
target = 1.0 if positive else 0.0

profile.base_reliability += learning_rate * (target - profile.base_reliability)
profile.base_reliability = clamp(0.1, 0.95)

# EMA for trend
alpha = 0.3
profile.recency_trend = alpha * signal_value + (1 - alpha) * profile.recency_trend
```

**Confidence Modulation:**
```python
# Geometric mean balances extraction confidence with source reliability
modulated = sqrt(extraction_confidence * source_reliability)

# Cold start penalty (< 10 signals)
if signal_count < 10:
  cold_start_factor = 0.7 + 0.3 * (signal_count / 10)
  modulated *= cold_start_factor
```

---

### 5. Multi-Tenant Isolation (OrgContext)

**Request-scoped org_id via Python contextvars:**
```python
# Set on WebSocket connection or API request
OrgContext.set(org_id)

# All database queries automatically filtered
_org_filter(query, table_name)
```

**Org-scoped tables:**
- recordings, topics, insights, agent_tasks, speakers
- conversations, news_feed_items, feedback, gardener_events, chunks

**CompanyState per org:**
- Stored in Supabase keyed by `organization_id`
- Separate synthesis, attention manifests, source quality profiles

---

## What Brain Provides (Enrichment for Meeting-Based Suggestions)

When generating prompts from a meeting task, the brain adds:

**1. Past Decisions**
- "Note: Last month we decided to use PostgreSQL, not MongoDB"
- "Relevant: Team agreed on REST over GraphQL"

**2. Active Themes**
- "Context: The team is focused on 'Q1 launch' - prioritize accordingly"
- "Theme: 'API redesign' is active - consider alignment"

**3. Known Tensions**
- "Tension: There's ongoing debate about 'scope vs timeline'"
- "Watch out: Previous discussions showed concern about performance"

**4. Entity Context**
- "Note: Sarah mentioned this same feature last week"
- "Context: This project was discussed in 3 previous meetings"

---

## User Interaction Model

### Step 1: Meeting Input
User records or pastes a meeting transcript.

### Step 2: Processing
Red Box processes:
- Deduplicates overlapping audio from multiple devices
- Extracts decisions, tasks, insights
- Updates the brain in background (Gardener synthesis)

### Step 3: Meeting View (PRIMARY UI)
User sees **this specific meeting** with:
- Full transcript
- Extracted items (decisions, tasks, insights)
- Detected links to projects

### Step 4: Task Selection
User reviews tasks from the meeting and can:
- Click "Generate Prompt" on specific tasks
- The task becomes a code suggestion

### Step 5: Prompt Generation
App generates prompt **for this task** enriched by brain:

```markdown
# Implement user authentication

> From meeting on 2024-01-15

## What was discussed in this meeting
[Relevant transcript excerpt]

## Brain Context (enrichment from past meetings)
- Past decision: "Use JWT tokens" (from Dec meeting)
- Theme: "Security focus" is active
- Tension: "Move fast vs thorough testing"

## Project Context
[README excerpt, relevant files]

## Implementation Plan
[Generated based on meeting + brain]
```

### Step 6: Execution
User clicks "Execute" → Claude Code runs in worktree.

### Step 7: Approval (App Only)
User reviews diff in app → approves → merged to main.

---

## Key Architecture Decisions

### 1. Brain is Background, Not Primary
- Gardener synthesis runs after each Engine cycle
- CompanyState maintains themes/tensions
- But user interacts with individual meetings, not the brain dashboard

### 2. No Recording ID in Brain Writes
- Engine writes to brain at org-level only
- Decisions/insights not tied to specific recordings
- Enables cross-meeting intelligence without recording dependency

### 3. Worktrees for Isolation
- Each suggestion gets its own git worktree
- Agent can experiment freely without breaking main
- Merges only via app approval endpoint

### 4. Attention Manifest Feedback Loop
- Extraction → Synthesis → Attention Manifest → Extraction
- Creates virtuous learning cycle
- Source quality learned over time

---

## Database Schema Summary

**Ingestion:**
- `chunks` - Raw transcript fragments (append-only)

**Brain:**
- `company_state` - Serialized CompanyState per org
- `insights` - Extracted decisions/insights
- `agent_tasks` - Actionable tasks with suggested prompts
- `gardener_events` - Event queue for processing

**Projects:**
- `projects` - Registered codebases (local path or GitHub URL)
- `org_project_links` - Links with keywords for auto-matching

**Suggestions:**
- `suggestions` - Generated code suggestions with brain context
- `executions` - Execution tracking (running/completed/failed)

**Embeddings:**
- `embeddings` - Vector store (1536 dimensions via OpenAI)

---

## Success Criteria

**MVP works when:**
1. Record/paste a meeting transcript
2. See extracted decisions and tasks
3. Select task → generate code prompt with brain context
4. Prompt written to `.claude/suggestions/`
5. Claude Code executes in worktree
6. User approves via app → code merged

**v1 works when:**
1. Real-time recording via WebSocket
2. Multi-device deduplication works
3. Brain enriches suggestions with past decisions
4. Multiple projects managed
5. Source quality learned over time
6. Deployable on Railway
