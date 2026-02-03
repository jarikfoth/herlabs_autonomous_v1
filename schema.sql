-- Intelligence Hub - Complete Database Schema
-- Run this in your Supabase SQL editor

-- ============ EXTENSIONS ============

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- ============ AUTH & ORGANIZATIONS ============

-- Organizations (replaces old 'orgs' table)
CREATE TABLE IF NOT EXISTS organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    invite_code TEXT UNIQUE NOT NULL DEFAULT encode(gen_random_bytes(6), 'hex'),
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_organizations_invite_code ON organizations(invite_code);

-- Organization Members (user-org relationships)
CREATE TABLE IF NOT EXISTS organization_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member')),
    display_name TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE(organization_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_org_members_org_id ON organization_members(organization_id);
CREATE INDEX IF NOT EXISTS idx_org_members_user_id ON organization_members(user_id);

-- ============ INGESTION ============

-- Transcript chunks (from Deepgram or paste)
CREATE TABLE IF NOT EXISTS chunks (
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

CREATE INDEX IF NOT EXISTS idx_chunks_org_id ON chunks(org_id);
CREATE INDEX IF NOT EXISTS idx_chunks_unprocessed ON chunks(org_id, processed, timestamp) WHERE processed = FALSE;
CREATE INDEX IF NOT EXISTS idx_chunks_timestamp ON chunks(org_id, timestamp);

-- ============ BRAIN ============

-- Company State (persistent brain state per org)
CREATE TABLE IF NOT EXISTS company_state (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID UNIQUE NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    state JSONB NOT NULL DEFAULT '{}',
    updated_at TIMESTAMPTZ DEFAULT now()
);

-- Insights (extracted decisions, insights, topics)
CREATE TABLE IF NOT EXISTS insights (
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

CREATE INDEX IF NOT EXISTS idx_insights_org_id ON insights(org_id);
CREATE INDEX IF NOT EXISTS idx_insights_type ON insights(org_id, type);

-- Agent Tasks (actionable items from meetings)
CREATE TABLE IF NOT EXISTS agent_tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    meeting_id UUID,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    suggested_prompt TEXT,
    source_chunk_ids UUID[],
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'rejected')),
    suggested_project_id UUID,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_org_id ON agent_tasks(org_id);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks(org_id, status);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_meeting ON agent_tasks(meeting_id) WHERE meeting_id IS NOT NULL;

-- Gardener Events (event queue for brain processing)
CREATE TABLE IF NOT EXISTS gardener_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    summary TEXT,
    metadata JSONB,
    processed BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gardener_events_unprocessed ON gardener_events(org_id) WHERE processed = FALSE;

-- Legacy: Decisions table (for backward compatibility)
CREATE TABLE IF NOT EXISTS decisions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    context TEXT,
    confidence TEXT DEFAULT 'medium',
    meeting_context TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_decisions_org_id ON decisions(org_id);

-- Meetings (processed transcripts and conversations)
CREATE TABLE IF NOT EXISTS meetings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    title TEXT,
    transcript TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'paste' CHECK (source_type IN ('paste', 'real_time')),
    processed BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_meetings_org_id ON meetings(org_id);
CREATE INDEX IF NOT EXISTS idx_meetings_created_at ON meetings(org_id, created_at DESC);

-- ============ PROJECTS & LINKS ============

-- Projects (registered codebases)
CREATE TABLE IF NOT EXISTS projects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    repo_url TEXT,
    description TEXT,
    indexed_at TIMESTAMPTZ,
    index_data JSONB,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_projects_org_id ON projects(org_id);

-- Organization-Project Links (with keywords for matching)
CREATE TABLE IF NOT EXISTS org_project_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    auto_suggest BOOLEAN DEFAULT TRUE,
    keywords TEXT[],
    created_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE(org_id, project_id)
);

CREATE INDEX IF NOT EXISTS idx_org_project_links_org ON org_project_links(org_id);

-- ============ SUGGESTIONS & EXECUTION ============

-- Suggestions (generated from meetings)
CREATE TABLE IF NOT EXISTS suggestions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id UUID REFERENCES agent_tasks(id),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    plan TEXT NOT NULL,
    meeting_context TEXT,
    org_context TEXT,
    change_type TEXT DEFAULT 'feature',
    affected_areas TEXT[],
    brain_context JSONB,
    branch_name TEXT,
    worktree_path TEXT,
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'ready', 'merged', 'rejected')),
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_suggestions_org_id ON suggestions(org_id);
CREATE INDEX IF NOT EXISTS idx_suggestions_project_id ON suggestions(project_id);
CREATE INDEX IF NOT EXISTS idx_suggestions_status ON suggestions(status);

-- Executions (Claude Code runs)
CREATE TABLE IF NOT EXISTS executions (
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

CREATE INDEX IF NOT EXISTS idx_executions_suggestion_id ON executions(suggestion_id);
CREATE INDEX IF NOT EXISTS idx_executions_status ON executions(status);

-- ============ EMBEDDINGS ============

-- Embeddings (for semantic search)
CREATE TABLE IF NOT EXISTS embeddings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL,
    source_id UUID NOT NULL,
    content TEXT NOT NULL,
    embedding vector(1536) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_embeddings_org_id ON embeddings(org_id);
CREATE INDEX IF NOT EXISTS idx_embeddings_source ON embeddings(source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_embeddings_vector ON embeddings USING hnsw (embedding vector_cosine_ops);

-- ============ RPC FUNCTIONS ============

-- Get user's organization membership
CREATE OR REPLACE FUNCTION get_user_organization(p_user_id UUID)
RETURNS TABLE (
    org_id UUID,
    org_name TEXT,
    role TEXT,
    display_name TEXT
)
LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN
    RETURN QUERY
    SELECT
        o.id,
        o.name,
        om.role,
        om.display_name
    FROM organization_members om
    JOIN organizations o ON o.id = om.organization_id
    WHERE om.user_id = p_user_id
    LIMIT 1;
END;
$$;

-- Join organization by invite code
CREATE OR REPLACE FUNCTION join_organization_by_invite(
    p_user_id UUID,
    p_invite_code TEXT,
    p_display_name TEXT DEFAULT NULL
)
RETURNS TABLE (
    org_id UUID,
    org_name TEXT,
    success BOOLEAN
)
LANGUAGE plpgsql SECURITY DEFINER AS $$
DECLARE
    v_org_id UUID;
    v_org_name TEXT;
BEGIN
    SELECT id, name INTO v_org_id, v_org_name
    FROM organizations
    WHERE invite_code = p_invite_code;

    IF v_org_id IS NULL THEN
        RETURN QUERY SELECT NULL::UUID, NULL::TEXT, FALSE;
        RETURN;
    END IF;

    IF EXISTS (
        SELECT 1 FROM organization_members
        WHERE user_id = p_user_id AND organization_id = v_org_id
    ) THEN
        RETURN QUERY SELECT v_org_id, v_org_name, TRUE;
        RETURN;
    END IF;

    INSERT INTO organization_members (organization_id, user_id, role, display_name)
    VALUES (v_org_id, p_user_id, 'member', p_display_name);

    RETURN QUERY SELECT v_org_id, v_org_name, TRUE;
END;
$$;

-- Vector similarity search (global)
CREATE OR REPLACE FUNCTION match_embeddings(
    query_embedding vector(1536),
    match_threshold float,
    match_count int
)
RETURNS TABLE (
    id UUID,
    org_id UUID,
    source_type TEXT,
    source_id UUID,
    content TEXT,
    similarity float
)
LANGUAGE plpgsql AS $$
BEGIN
    RETURN QUERY
    SELECT
        e.id,
        e.org_id,
        e.source_type,
        e.source_id,
        e.content,
        1 - (e.embedding <=> query_embedding) AS similarity
    FROM embeddings e
    WHERE 1 - (e.embedding <=> query_embedding) > match_threshold
    ORDER BY e.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;

-- Org-scoped vector similarity search
CREATE OR REPLACE FUNCTION match_embeddings_by_org(
    query_embedding vector(1536),
    p_org_id UUID,
    match_threshold float,
    match_count int
)
RETURNS TABLE (
    id UUID,
    source_type TEXT,
    source_id UUID,
    content TEXT,
    similarity float
)
LANGUAGE plpgsql AS $$
BEGIN
    RETURN QUERY
    SELECT
        e.id,
        e.source_type,
        e.source_id,
        e.content,
        1 - (e.embedding <=> query_embedding) AS similarity
    FROM embeddings e
    WHERE e.org_id = p_org_id
      AND 1 - (e.embedding <=> query_embedding) > match_threshold
    ORDER BY e.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;

-- ============ ROW LEVEL SECURITY ============

-- Enable RLS on key tables
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE organization_members ENABLE ROW LEVEL SECURITY;

-- Organizations RLS
DROP POLICY IF EXISTS "Users can view their organizations" ON organizations;
CREATE POLICY "Users can view their organizations"
    ON organizations FOR SELECT
    USING (
        id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid()
        )
    );

DROP POLICY IF EXISTS "Authenticated users can create organizations" ON organizations;
CREATE POLICY "Authenticated users can create organizations"
    ON organizations FOR INSERT
    WITH CHECK (auth.uid() IS NOT NULL);

-- Organization members RLS
DROP POLICY IF EXISTS "Users can view members of their organizations" ON organization_members;
CREATE POLICY "Users can view members of their organizations"
    ON organization_members FOR SELECT
    USING (
        organization_id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid()
        )
    );

DROP POLICY IF EXISTS "Users can join organizations" ON organization_members;
CREATE POLICY "Users can join organizations"
    ON organization_members FOR INSERT
    WITH CHECK (user_id = auth.uid());

DROP POLICY IF EXISTS "Owners and admins can update members" ON organization_members;
CREATE POLICY "Owners and admins can update members"
    ON organization_members FOR UPDATE
    USING (
        organization_id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid() AND role IN ('owner', 'admin')
        )
    );

DROP POLICY IF EXISTS "Owners and admins can remove members" ON organization_members;
CREATE POLICY "Owners and admins can remove members"
    ON organization_members FOR DELETE
    USING (
        organization_id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid() AND role IN ('owner', 'admin')
        )
        OR user_id = auth.uid()
    );

-- ============ DEFAULT DATA ============

-- Create default organization for development
INSERT INTO organizations (id, name, invite_code)
VALUES ('00000000-0000-0000-0000-000000000001', 'Default Organization', 'default0')
ON CONFLICT (id) DO NOTHING;
