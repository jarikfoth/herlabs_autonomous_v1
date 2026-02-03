'use client';

import { useState, useEffect, useCallback } from 'react';
import { brainApi, CompanyState, Dashboard, Theme, Tension, Decision, BrainContext } from '@/lib/api';

interface UseBrainResult {
  state: CompanyState | null;
  dashboard: Dashboard | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  synthesize: (strategy?: 'full' | 'incremental' | 'update') => Promise<void>;
}

export function useBrain(): UseBrainResult {
  const [state, setState] = useState<CompanyState | null>(null);
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadBrain = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const [stateData, dashboardData] = await Promise.all([
        brainApi.getState().catch((err) => {
          console.error('Failed to load brain state:', err);
          return null;
        }),
        brainApi.getDashboard().catch((err) => {
          console.error('Failed to load dashboard:', err);
          return null;
        }),
      ]);
      setState(stateData);
      setDashboard(dashboardData);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load brain');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBrain();
  }, [loadBrain]);

  const synthesize = useCallback(async (strategy?: 'full' | 'incremental' | 'update') => {
    setLoading(true);
    try {
      const newState = await brainApi.synthesize(strategy);
      setState(newState);
      // Refresh dashboard after synthesis
      const dashboardData = await brainApi.getDashboard();
      setDashboard(dashboardData);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Synthesis failed');
    } finally {
      setLoading(false);
    }
  }, []);

  return { state, dashboard, loading, error, refresh: loadBrain, synthesize };
}

interface UseThemesResult {
  themes: Theme[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

export function useThemes(): UseThemesResult {
  const [themes, setThemes] = useState<Theme[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadThemes = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const data = await brainApi.getThemes();
      setThemes(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load themes');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadThemes();
  }, [loadThemes]);

  return { themes, loading, error, refresh: loadThemes };
}

interface UseTensionsResult {
  tensions: Tension[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

export function useTensions(): UseTensionsResult {
  const [tensions, setTensions] = useState<Tension[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadTensions = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const data = await brainApi.getTensions();
      setTensions(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load tensions');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadTensions();
  }, [loadTensions]);

  return { tensions, loading, error, refresh: loadTensions };
}

interface UseDecisionsResult {
  decisions: Decision[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

export function useDecisions(limit?: number): UseDecisionsResult {
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadDecisions = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const data = await brainApi.getDecisions(limit);
      setDecisions(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load decisions');
    } finally {
      setLoading(false);
    }
  }, [limit]);

  useEffect(() => {
    loadDecisions();
  }, [loadDecisions]);

  return { decisions, loading, error, refresh: loadDecisions };
}

export async function getBrainContext(taskDescription: string): Promise<BrainContext> {
  return brainApi.getContext(taskDescription);
}
