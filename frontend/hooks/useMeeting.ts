'use client';

import { useState, useEffect, useCallback } from 'react';
import { meetingApi, Meeting, AgentTask } from '@/lib/api';

interface UseMeetingResult {
  meeting: Meeting | null;
  tasks: AgentTask[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

export function useMeeting(meetingId: string | null): UseMeetingResult {
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadMeeting = useCallback(async () => {
    if (!meetingId) {
      setMeeting(null);
      setTasks([]);
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const [meetingData, tasksData] = await Promise.all([
        meetingApi.get(meetingId),
        meetingApi.getTasks(meetingId),
      ]);
      setMeeting(meetingData);
      setTasks(tasksData);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load meeting');
    } finally {
      setLoading(false);
    }
  }, [meetingId]);

  useEffect(() => {
    loadMeeting();
  }, [loadMeeting]);

  return { meeting, tasks, loading, error, refresh: loadMeeting };
}

interface UseMeetingsListResult {
  meetings: Meeting[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  pasteTranscript: (text: string) => Promise<Meeting>;
}

export function useMeetingsList(): UseMeetingsListResult {
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadMeetings = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const data = await meetingApi.list();
      setMeetings(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load meetings');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadMeetings();
  }, [loadMeetings]);

  const pasteTranscript = useCallback(async (text: string) => {
    const meeting = await meetingApi.pasteTranscript(text);
    setMeetings(prev => [meeting, ...prev]);
    return meeting;
  }, []);

  return { meetings, loading, error, refresh: loadMeetings, pasteTranscript };
}
