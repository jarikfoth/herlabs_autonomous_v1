'use client';

import { createContext, useContext, useEffect, useState, ReactNode } from 'react';
import { User, Session } from '@supabase/supabase-js';
import { createClient } from '@/lib/supabase';
import { authApi, Organization, OrganizationMember } from '@/lib/api';

interface AuthState {
  user: User | null;
  session: Session | null;
  organization: Organization | null;
  members: OrganizationMember[];
  loading: boolean;
  error: string | null;
}

interface AuthContextValue extends AuthState {
  signIn: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  createOrganization: (name: string) => Promise<Organization>;
  joinOrganization: (inviteCode: string, displayName?: string) => Promise<void>;
  refreshOrganization: () => Promise<void>;
  regenerateInviteCode: () => Promise<string>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({
    user: null,
    session: null,
    organization: null,
    members: [],
    loading: true,
    error: null,
  });

  const supabase = createClient();

  useEffect(() => {
    // Get initial session
    supabase.auth.getSession().then(({ data: { session } }) => {
      setState(prev => ({ ...prev, user: session?.user ?? null, session }));
      if (session) {
        loadOrganization();
      } else {
        setState(prev => ({ ...prev, loading: false }));
      }
    });

    // Listen for auth changes
    const { data: { subscription } } = supabase.auth.onAuthStateChange(
      async (_event, session) => {
        setState(prev => ({ ...prev, user: session?.user ?? null, session }));
        if (session) {
          await loadOrganization();
        } else {
          setState(prev => ({
            ...prev,
            organization: null,
            members: [],
            loading: false
          }));
        }
      }
    );

    return () => subscription.unsubscribe();
  }, []);

  const loadOrganization = async () => {
    try {
      const { organization } = await authApi.me();
      if (organization) {
        const members = await authApi.getMembers(organization.id);
        setState(prev => ({ ...prev, organization, members, loading: false, error: null }));
      } else {
        setState(prev => ({ ...prev, organization: null, members: [], loading: false }));
      }
    } catch (err) {
      setState(prev => ({
        ...prev,
        loading: false,
        error: err instanceof Error ? err.message : 'Failed to load organization'
      }));
    }
  };

  const signIn = async (email: string, password: string) => {
    setState(prev => ({ ...prev, loading: true, error: null }));
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) {
      setState(prev => ({ ...prev, loading: false, error: error.message }));
      throw error;
    }
  };

  const signUp = async (email: string, password: string) => {
    setState(prev => ({ ...prev, loading: true, error: null }));
    const { error } = await supabase.auth.signUp({ email, password });
    if (error) {
      setState(prev => ({ ...prev, loading: false, error: error.message }));
      throw error;
    }
  };

  const signOut = async () => {
    await supabase.auth.signOut();
    setState(prev => ({
      ...prev,
      user: null,
      session: null,
      organization: null,
      members: []
    }));
  };

  const createOrganization = async (name: string) => {
    const organization = await authApi.createOrganization(name);
    await loadOrganization();
    return organization;
  };

  const joinOrganization = async (inviteCode: string, displayName?: string) => {
    await authApi.joinOrganization(inviteCode, displayName);
    await loadOrganization();
  };

  const refreshOrganization = async () => {
    await loadOrganization();
  };

  const regenerateInviteCode = async () => {
    if (!state.organization) throw new Error('No organization');
    const { invite_code } = await authApi.regenerateInvite(state.organization.id);
    setState(prev => prev.organization ? {
      ...prev,
      organization: { ...prev.organization, invite_code }
    } : prev);
    return invite_code;
  };

  return (
    <AuthContext.Provider
      value={{
        ...state,
        signIn,
        signUp,
        signOut,
        createOrganization,
        joinOrganization,
        refreshOrganization,
        regenerateInviteCode,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
