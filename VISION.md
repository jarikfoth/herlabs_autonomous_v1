# Autonomous Codebase Engine - Vision & Architecture

> An AI system that listens to dev meetings and autonomously prototypes code changes in isolated sandboxes. Humans approve merges, not edits.

---

## Core Thesis

**AI can make sense of unstructured dev conversations and translate them into working code.**

The key insight: Instead of extracting individual tasks and applying them chaotically, take the WHOLE transcript and apply it HOLISTICALLY against the full codebase context.

---

## What We're Building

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
│  (Reused from Ambient V2)                                        │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                        ORG BRAIN                                 │
│                                                                  │
│  Tacit Knowledge          │  Formalized Knowledge               │
│  (from meetings)          │  (from codebases)                   │
│  - Decisions made         │  - Architecture patterns            │
│  - Team preferences       │  - Existing code                    │
│  - Themes/tensions        │  - Project structure                │
│                           │                                      │
│  ◄────── GARDENER keeps both alive and cross-referenced ──────► │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    SUGGESTION ENGINE                             │
│                                                                  │
│  Takes: Transcript + Org Context + Codebase                     │
│  Produces: HOLISTIC implementation suggestions                   │
│                                                                  │
│  "Based on the meeting, here's what should be built..."         │
│  "This relates to decision X from last week..."                 │
│  "Affects project Y, recommend new branch..."                   │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    SANDBOX EXECUTION                             │
│                                                                  │
│  Each suggestion gets a GIT WORKTREE:                           │
│                                                                  │
│  main/                    worktrees/                            │
│  └── project-a/           ├── suggestion-001/  ← Agent works    │
│      └── (untouched)      ├── suggestion-002/    here safely    │
│                           └── suggestion-003/                   │
│                                                                  │
│  Agent can "fuck around" without messing up main.               │
│  Claude Code runs in worktree with full context.                │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    APPROVAL INTERFACE                            │
│                                                                  │
│  1. WEB UI: View suggestions, see diffs, approve/reject merges  │
│                                                                  │
│  2. IDE INTEGRATION (via .claude/suggestions/):                 │
│     - Markdown files track all pending suggestions              │
│     - Any Claude Code session can explain them                  │
│     - "What suggestions are pending for this project?"          │
│     - Review changes, understand rationale                      │
│                                                                  │
│  Human approves MERGES, not individual edits.                   │
└─────────────────────────────────────────────────────────────────┘
```

---

## Components

### 1. Recording + Red Box Engine (from Ambient)

**What it does:**
- Mac client records meetings via Deepgram
- Chunks sent to server with org_id, device_id, timestamp
- Engine runs every N minutes per org
- Groups similar chunks (same conversation from multiple devices)
- Deduplicates overlapping content
- Runs extraction

**What we reuse:**
- `services/engine.py` - Core red box logic
- `services/transcription.py` - Deepgram integration
- Chunk model and ingestion

### 2. Extraction Pipeline (from Ambient, adapted)

**What we extract for code focus:**
| Field | Purpose |
|-------|---------|
| `decisions` | Technical/architectural decisions |
| `tasks` | Features to build, bugs to fix, refactors |
| `entities.projects` | Which codebases are discussed |
| `entities.people` | Who is responsible |
| `implications` | What else is affected |
| `cross_topic_tags` | Related concepts for retrieval |

**What we skip:**
- News feed events (not needed)
- Dashboard-specific formatting

**What we add:**
- Code-specific extraction prompts
- Feature vs bug vs refactor classification
- Complexity/scope estimation

### 3. Org Brain (adapted from Ambient)

**Tacit Knowledge (from meetings):**
```
decisions       - What was decided and why
themes          - What the team is focused on
tensions        - Conflicts, competing priorities
attention       - What to watch for
```

**Formalized Knowledge (NEW - from codebases):**
```
projects        - Registered codebases (path, repo URL)
codebase_index  - Key files, patterns, architecture
project_context - Embeddings of code + docs
```

**Gardener keeps both alive:**
- After each session: synthesize new info
- Cross-reference tacit ↔ formalized
- Update themes/tensions based on code progress
- Surface when code contradicts decisions

### 4. Codebase Integration (NEW)

**Onboarding a codebase:**
1. User adds project: path or GitHub URL
2. System indexes:
   - README, docs, architecture files
   - Key source files (entry points, core modules)
   - Package.json, pyproject.toml, etc.
3. Creates embeddings for semantic search
4. Monitors for changes

**During suggestion generation:**
1. Identify which project(s) meeting relates to
2. Retrieve relevant codebase context
3. Include in Claude Code prompt
4. Agent has full awareness of existing code

### 5. Sandbox/Worktree System (NEW - Core Innovation)

**The problem:** Agent needs to experiment without breaking things.

**The solution:** Git worktrees.

```bash
# Project structure
/projects
  /my-app              # Main working directory (untouched)
    /.git              # Shared git directory
    /src
    /...

/worktrees
  /suggestion-001      # Isolated worktree for suggestion 1
    /src               # Full copy, separate branch
    /...
  /suggestion-002      # Another suggestion, another worktree
    /src
    /...
```

**Workflow:**
```bash
# 1. New suggestion comes in
git worktree add /worktrees/suggestion-001 -b suggestion-001

# 2. Claude Code agent works in /worktrees/suggestion-001
#    Can make any changes, run tests, iterate

# 3. When ready for review, agent commits
cd /worktrees/suggestion-001
git add . && git commit -m "Implement dark mode toggle"

# 4. User reviews in UI, approves merge
cd /projects/my-app
git merge suggestion-001

# 5. Cleanup
git worktree remove /worktrees/suggestion-001
git branch -d suggestion-001
```

**Benefits:**
- Agent can't accidentally break main
- Multiple suggestions can be in-flight simultaneously
- Standard git merge workflow for approval
- Easy to discard rejected suggestions
- Worktrees are lightweight (shared .git)

### 6. Claude Code Integration

**How we invoke Claude Code:**
```python
import subprocess

def execute_suggestion(suggestion, worktree_path):
    """Spawn Claude Code to implement a suggestion."""

    prompt = f"""
    You are implementing this suggestion:

    ## Summary
    {suggestion.title}

    ## Context from meeting
    {suggestion.meeting_context}

    ## Org context
    {suggestion.org_context}

    ## Instructions
    Implement this holistically. You have access to the full codebase.
    When done, commit your changes with a clear message.
    Run tests if available.
    """

    # Write prompt to file for Claude Code to read
    prompt_file = f"{worktree_path}/.claude/current_task.md"

    # Spawn Claude Code in worktree directory
    subprocess.run(
        ["claude", "--prompt", prompt_file],
        cwd=worktree_path,
        capture_output=True
    )
```

**Alternative: Claude Code SDK** (if available)
- More programmatic control
- Better error handling
- Streaming output

### 7. IDE Integration via Markdown

**Structure in each project:**
```
.claude/
  suggestions/
    index.md              # Overview of all suggestions
    suggestion-001.md     # Full details
    suggestion-002.md
```

**index.md example:**
```markdown
# Pending Suggestions

## Active
- [suggestion-001](./suggestion-001.md) - Add dark mode toggle
- [suggestion-002](./suggestion-002.md) - Refactor auth module

## Recently Merged
- suggestion-000 - Initial setup (merged 2024-01-15)
```

**suggestion-001.md example:**
```markdown
# Suggestion: Add dark mode toggle

**Status:** In Progress
**Branch:** suggestion-001
**Worktree:** /worktrees/suggestion-001
**Created:** 2024-01-20
**From Meeting:** 2024-01-20 standup

## Summary
Add a dark mode toggle to the settings page.

## Meeting Context
> "We should add dark mode, users keep asking for it"
> "Put it in settings, make it persist to localStorage"

## Org Context
- Team prefers Tailwind for styling
- Previous decision: use CSS variables for theming

## Implementation Plan
1. Add CSS variables for dark theme colors
2. Create ThemeToggle component
3. Add to settings page
4. Persist preference to localStorage

## Current Status
Agent is implementing step 2...

## How to Review
```bash
cd /worktrees/suggestion-001
git diff main
```
```

**Benefits:**
- Any Claude Code session can read these files
- User asks: "What suggestions are pending?" → Claude reads index.md
- User asks: "Explain suggestion 001" → Claude reads suggestion-001.md
- Full transparency without leaving IDE

### 8. Approval UI

**Simple web interface:**
- List of pending suggestions
- For each: summary, diff preview, meeting context
- Actions: Approve (merge), Reject (delete worktree), Request changes

**NOT approving individual edits:**
- Too cumbersome
- Agent iterates in sandbox until ready
- Human reviews final result, approves merge

---

## Data Model

```sql
-- Org brain
CREATE TABLE orgs (
  id UUID PRIMARY KEY,
  name TEXT,
  created_at TIMESTAMPTZ
);

CREATE TABLE decisions (
  id UUID PRIMARY KEY,
  org_id UUID REFERENCES orgs(id),
  title TEXT,
  summary TEXT,
  context TEXT,
  confidence TEXT,
  meeting_id UUID,
  created_at TIMESTAMPTZ
);

CREATE TABLE themes (
  id UUID PRIMARY KEY,
  org_id UUID REFERENCES orgs(id),
  label TEXT,
  status TEXT,  -- active, emerging, fading
  updated_at TIMESTAMPTZ
);

-- Projects
CREATE TABLE projects (
  id UUID PRIMARY KEY,
  org_id UUID REFERENCES orgs(id),
  name TEXT,
  path TEXT,  -- Local path
  repo_url TEXT,  -- GitHub URL (optional)
  description TEXT,
  indexed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ
);

-- Suggestions
CREATE TABLE suggestions (
  id UUID PRIMARY KEY,
  org_id UUID REFERENCES orgs(id),
  project_id UUID REFERENCES projects(id),
  meeting_id UUID,
  title TEXT,
  summary TEXT,
  plan TEXT,
  meeting_context TEXT,
  org_context TEXT,
  branch_name TEXT,
  worktree_path TEXT,
  status TEXT,  -- pending, in_progress, ready, approved, rejected
  created_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ
);

CREATE TABLE executions (
  id UUID PRIMARY KEY,
  suggestion_id UUID REFERENCES suggestions(id),
  status TEXT,  -- running, completed, failed
  logs TEXT,
  commit_sha TEXT,
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ
);

-- Embeddings for retrieval
CREATE TABLE embeddings (
  id UUID PRIMARY KEY,
  org_id UUID REFERENCES orgs(id),
  source_type TEXT,  -- decision, meeting, codebase
  source_id UUID,
  content TEXT,
  embedding vector(1536),
  created_at TIMESTAMPTZ
);
```

---

## Build Plan

### Phase 1: Foundation
- [ ] Project setup (FastAPI, Supabase)
- [ ] Basic data model (orgs, projects, suggestions)
- [ ] Project registration (add local path)
- [ ] Basic codebase indexing

### Phase 2: Transcript → Suggestion
- [ ] Transcript input (paste for MVP)
- [ ] Extraction pipeline (adapt from ambient)
- [ ] Suggestion generation (Claude)
- [ ] Store suggestions in DB

### Phase 3: Sandbox Execution
- [ ] Worktree management (create, list, remove)
- [ ] Claude Code integration (subprocess)
- [ ] Execution tracking
- [ ] Markdown file generation for IDE

### Phase 4: Approval Flow
- [ ] Basic web UI (list suggestions)
- [ ] Diff preview
- [ ] Approve/reject actions
- [ ] Merge automation

### Phase 5: Org Brain
- [ ] Decision/theme storage
- [ ] Embedding generation
- [ ] Context retrieval for suggestions
- [ ] Gardener synthesis (simplified)

### Phase 6: Full Loop
- [ ] Recording integration (Deepgram)
- [ ] Red box engine
- [ ] Multi-device deduplication
- [ ] Continuous operation

---

## Open Questions

1. **Multi-project suggestions**: When meeting discusses multiple projects, how to split?
2. **Conflict resolution**: When suggestion conflicts with concurrent manual changes?
3. **Agent iteration**: How many rounds should agent iterate before marking "ready"?
4. **Test requirements**: Should we require tests pass before allowing approval?

---

## Success Criteria

**MVP works when:**
1. Paste a meeting transcript
2. System suggests code changes for the right project
3. Agent implements in isolated worktree
4. User can see suggestion in IDE via markdown
5. User approves, code merges cleanly
6. Project has new working feature

**v1 works when:**
1. Recording happens automatically (Mac client)
2. Multiple devices in same meeting deduplicate correctly
3. Org context informs suggestions ("we decided X last week")
4. Multiple projects managed simultaneously
5. Continuous operation without manual intervention
