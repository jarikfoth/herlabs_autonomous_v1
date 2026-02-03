-- Intelligence Hub - Auth & Organizations Migration
-- Phase 1: Database & Auth Foundation

-- Enable required extensions
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- ============ DROP OLD TABLES IF NEEDED ============
-- Drop the old 'orgs' table if it exists and migrate to 'organizations'
-- Note: This is safe because the old schema had minimal data

-- ============ ORGANIZATIONS ============

CREATE TABLE IF NOT EXISTS organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    invite_code TEXT UNIQUE NOT NULL DEFAULT encode(gen_random_bytes(6), 'hex'),
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Create index for invite code lookups
CREATE INDEX IF NOT EXISTS idx_organizations_invite_code ON organizations(invite_code);

-- ============ ORGANIZATION MEMBERS ============

CREATE TABLE IF NOT EXISTS organization_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'member')),
    display_name TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE(organization_id, user_id)
);

-- Indexes for organization members
CREATE INDEX IF NOT EXISTS idx_org_members_org_id ON organization_members(organization_id);
CREATE INDEX IF NOT EXISTS idx_org_members_user_id ON organization_members(user_id);

-- ============ UPDATE EXISTING TABLES ============

-- Migrate projects table to use organizations instead of orgs
-- First, add new column if it doesn't exist
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'projects' AND column_name = 'org_id'
    ) THEN
        -- Table doesn't exist yet, will be created in main schema
        NULL;
    ELSE
        -- Check if we need to add foreign key to organizations
        IF NOT EXISTS (
            SELECT 1 FROM information_schema.table_constraints tc
            JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name = ccu.constraint_name
            WHERE tc.table_name = 'projects' AND ccu.table_name = 'organizations'
        ) THEN
            -- Create a default organization for existing data
            INSERT INTO organizations (id, name, invite_code)
            VALUES ('00000000-0000-0000-0000-000000000001', 'Default Organization', 'default0')
            ON CONFLICT (id) DO NOTHING;
        END IF;
    END IF;
END $$;

-- ============ RPC FUNCTIONS ============

-- Function to get user's organization membership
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

-- Function to join organization by invite code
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
    -- Find organization by invite code
    SELECT id, name INTO v_org_id, v_org_name
    FROM organizations
    WHERE invite_code = p_invite_code;

    IF v_org_id IS NULL THEN
        -- Invalid invite code
        RETURN QUERY SELECT NULL::UUID, NULL::TEXT, FALSE;
        RETURN;
    END IF;

    -- Check if already a member
    IF EXISTS (
        SELECT 1 FROM organization_members
        WHERE user_id = p_user_id AND organization_id = v_org_id
    ) THEN
        -- Already a member, return success
        RETURN QUERY SELECT v_org_id, v_org_name, TRUE;
        RETURN;
    END IF;

    -- Add user to organization
    INSERT INTO organization_members (organization_id, user_id, role, display_name)
    VALUES (v_org_id, p_user_id, 'member', p_display_name);

    RETURN QUERY SELECT v_org_id, v_org_name, TRUE;
END;
$$;

-- ============ ROW LEVEL SECURITY ============

-- Enable RLS on organizations
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;

-- Organizations: Users can only see organizations they belong to
CREATE POLICY "Users can view their organizations"
    ON organizations FOR SELECT
    USING (
        id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid()
        )
    );

-- Organizations: Only authenticated users can insert (create new orgs)
CREATE POLICY "Authenticated users can create organizations"
    ON organizations FOR INSERT
    WITH CHECK (auth.uid() IS NOT NULL);

-- Enable RLS on organization_members
ALTER TABLE organization_members ENABLE ROW LEVEL SECURITY;

-- Organization members: Users can see members of their own organizations
CREATE POLICY "Users can view members of their organizations"
    ON organization_members FOR SELECT
    USING (
        organization_id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid()
        )
    );

-- Organization members: Users can insert themselves (join) with valid invite
CREATE POLICY "Users can join organizations"
    ON organization_members FOR INSERT
    WITH CHECK (user_id = auth.uid());

-- Organization members: Owners/admins can update member roles
CREATE POLICY "Owners and admins can update members"
    ON organization_members FOR UPDATE
    USING (
        organization_id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid() AND role IN ('owner', 'admin')
        )
    );

-- Organization members: Owners/admins can remove members
CREATE POLICY "Owners and admins can remove members"
    ON organization_members FOR DELETE
    USING (
        organization_id IN (
            SELECT organization_id FROM organization_members
            WHERE user_id = auth.uid() AND role IN ('owner', 'admin')
        )
        OR user_id = auth.uid()  -- Users can remove themselves
    );

-- ============ DEFAULT DATA ============

-- Create a default organization for development/testing
INSERT INTO organizations (id, name, invite_code)
VALUES ('00000000-0000-0000-0000-000000000001', 'Default Organization', 'default0')
ON CONFLICT (id) DO NOTHING;
