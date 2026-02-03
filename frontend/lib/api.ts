import { createClient } from './supabase';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || '';

interface ApiOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE' | 'PATCH';
  body?: unknown;
  headers?: Record<string, string>;
}

export async function api<T>(endpoint: string, options: ApiOptions = {}): Promise<T> {
  const supabase = createClient();
  const { data: { session } } = await supabase.auth.getSession();

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...options.headers,
  };

  if (session?.access_token) {
    headers['Authorization'] = `Bearer ${session.access_token}`;
  }

  const response = await fetch(`${API_BASE}${endpoint}`, {
    method: options.method || 'GET',
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Request failed' }));
    throw new Error(error.detail || `HTTP ${response.status}`);
  }

  return response.json();
}

// Auth endpoints
export const authApi = {
  me: () => api<{ user: User; organization: Organization | null }>('/api/auth/me'),
  createOrganization: (name: string) =>
    api<Organization>('/api/auth/organizations', { method: 'POST', body: { name } }),
  joinOrganization: (inviteCode: string, displayName?: string) =>
    api<{ organization: Organization }>('/api/auth/join', {
      method: 'POST',
      body: { invite_code: inviteCode, display_name: displayName }
    }),
  getMembers: (orgId: string) =>
    api<OrganizationMember[]>(`/api/auth/organizations/${orgId}/members`),
  regenerateInvite: (orgId: string) =>
    api<{ invite_code: string }>(`/api/auth/organizations/${orgId}/regenerate-invite`, { method: 'POST' }),
};

// Brain endpoints
export const brainApi = {
  getState: () => api<CompanyState>('/api/brain/state'),
  getDashboard: () => api<Dashboard>('/api/brain/dashboard'),
  getThemes: () => api<Theme[]>('/api/brain/themes'),
  getTensions: () => api<Tension[]>('/api/brain/tensions'),
  getDecisions: (limit?: number) =>
    api<Decision[]>(`/api/brain/decisions${limit ? `?limit=${limit}` : ''}`),
  synthesize: (strategy?: string) =>
    api<CompanyState>('/api/brain/synthesize', { method: 'POST', body: { strategy } }),
  getContext: (taskDescription: string) =>
    api<BrainContext>('/api/brain/context', { method: 'POST', body: { task_description: taskDescription } }),
};

// Meeting endpoints
export const meetingApi = {
  list: () => api<Meeting[]>('/api/meetings'),
  get: (id: string) => api<Meeting>(`/api/meetings/${id}`),
  getTasks: (meetingId: string) => api<AgentTask[]>(`/api/meetings/${meetingId}/tasks`),
  pasteTranscript: (text: string) =>
    api<Meeting>('/api/meetings', { method: 'POST', body: { text } }),
};

// Project endpoints
export const projectApi = {
  list: () => api<Project[]>('/api/projects'),
  get: (id: string) => api<Project>(`/api/projects/${id}`),
  create: (data: { name: string; path?: string; repo_url?: string; description?: string }) =>
    api<Project>('/api/projects', { method: 'POST', body: data }),
  link: (projectId: string, keywords?: string[], autoSuggest?: boolean) =>
    api<void>(`/api/projects/${projectId}/link`, {
      method: 'POST',
      body: { keywords, auto_suggest: autoSuggest }
    }),
  reindex: (projectId: string) =>
    api<void>(`/api/projects/${projectId}/reindex`, { method: 'POST' }),
};

// Suggestion endpoints
export const suggestionApi = {
  list: (status?: string) =>
    api<Suggestion[]>(`/api/suggestions${status ? `?status=${status}` : ''}`),
  get: (id: string) => api<Suggestion>(`/api/suggestions/${id}`),
  getDiff: (id: string) => api<DiffResult>(`/api/suggestions/${id}/diff`),
  generate: (taskId: string, projectId: string) =>
    api<Suggestion>('/api/suggestions/generate', { method: 'POST', body: { task_id: taskId, project_id: projectId } }),
  execute: (id: string) =>
    api<{ execution_id: string }>(`/api/suggestions/${id}/execute`, { method: 'POST' }),
  approve: (id: string) =>
    api<{ merged: boolean; commit_sha: string }>(`/api/suggestions/${id}/approve`, { method: 'POST' }),
  reject: (id: string, reason?: string) =>
    api<void>(`/api/suggestions/${id}/reject`, { method: 'POST', body: { reason } }),
};

// Engine endpoints
export const engineApi = {
  status: () => api<{ status: string; last_run: string | null }>('/api/transcripts/engine/status'),
  process: () => api<void>('/api/transcripts/engine/process', { method: 'POST' }),
};

// Types
export interface User {
  id: string;
  email: string;
}

export interface Organization {
  id: string;
  name: string;
  invite_code: string;
  created_at: string;
}

export interface OrganizationMember {
  id: string;
  user_id: string;
  role: 'owner' | 'admin' | 'member';
  display_name: string | null;
  created_at: string;
}

export interface Theme {
  id: string;
  label: string;
  summary: string;
  confidence: number;
  status: 'active' | 'emerging' | 'fading' | 'resolved';
  evidence: string[];
}

export interface Tension {
  id: string;
  description: string;
  severity: 'low' | 'medium' | 'high' | 'critical';
  status: 'active' | 'monitoring' | 'resolved';
  signals: string[];
}

export interface Trajectory {
  direction: 'accelerating' | 'steady' | 'pivoting' | 'decelerating' | 'uncertain';
  confidence: number;
  signals: string[];
}

export interface AttentionManifest {
  watch_for: string[];
  tracking_tensions: string[];
  deprioritize: string[];
  entities_of_interest: string[];
  blind_spots: string[];
}

export interface CompanyState {
  themes: Theme[];
  tensions: Tension[];
  trajectory: Trajectory;
  attention_manifest: AttentionManifest;
}

export interface Dashboard {
  active_themes: Theme[];
  top_tensions: Tension[];
  trajectory: Trajectory;
  recent_decisions: Decision[];
}

export interface Decision {
  id: string;
  title: string;
  summary: string;
  confidence: 'high' | 'medium' | 'low';
  timestamp: string;
}

export interface BrainContext {
  themes: Theme[];
  tensions: Tension[];
  related_decisions: Decision[];
}

export interface Meeting {
  id: string;
  title: string | null;
  transcript: string;
  source_type: 'real_time' | 'paste';
  processed: boolean;
  created_at: string;
}

export interface AgentTask {
  id: string;
  title: string;
  description: string;
  suggested_prompt: string | null;
  status: 'pending' | 'in_progress' | 'completed' | 'rejected';
  suggested_project_id: string | null;
  created_at: string;
}

export interface Project {
  id: string;
  name: string;
  path: string;
  repo_url: string | null;
  description: string | null;
  indexed_at: string | null;
  keywords?: string[];
  auto_suggest?: boolean;
  created_at: string;
}

export interface Suggestion {
  id: string;
  project_id: string;
  task_id: string | null;
  title: string;
  summary: string;
  plan: string;
  change_type: string;
  affected_areas: string[];
  brain_context: BrainContext | null;
  status: 'pending' | 'in_progress' | 'ready' | 'merged' | 'rejected';
  branch_name: string | null;
  worktree_path: string | null;
  created_at: string;
}

export interface DiffResult {
  files_changed: number;
  additions: number;
  deletions: number;
  files: {
    path: string;
    status: 'added' | 'modified' | 'deleted';
    diff: string;
  }[];
}
