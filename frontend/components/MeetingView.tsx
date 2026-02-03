'use client';

import { useMeeting } from '@/hooks/useMeeting';
import { TaskCard } from './TaskCard';
import { TranscriptViewer } from './TranscriptViewer';
import { BrainContext } from './BrainContext';

interface MeetingViewProps {
  meetingId: string;
}

export function MeetingView({ meetingId }: MeetingViewProps) {
  const { meeting, tasks, loading, error, refresh } = useMeeting(meetingId);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-accent"></div>
      </div>
    );
  }

  if (error || !meeting) {
    return (
      <div className="text-center py-12">
        <p className="text-red-600">{error || 'Meeting not found'}</p>
      </div>
    );
  }

  const pendingTasks = tasks.filter(t => t.status === 'pending');
  const completedTasks = tasks.filter(t => t.status === 'completed');

  return (
    <div className="flex gap-6">
      {/* Main content */}
      <div className="flex-1 min-w-0">
        <div className="mb-6">
          <h1 className="text-2xl font-semibold text-gray-900">
            {meeting.title || 'Untitled Meeting'}
          </h1>
          <div className="mt-2 flex items-center gap-3 text-sm text-gray-500">
            <span>
              {new Date(meeting.created_at).toLocaleDateString([], {
                weekday: 'long',
                year: 'numeric',
                month: 'long',
                day: 'numeric',
                hour: '2-digit',
                minute: '2-digit',
              })}
            </span>
            <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${
              meeting.processed
                ? 'bg-green-100 text-green-800'
                : 'bg-yellow-100 text-yellow-800'
            }`}>
              {meeting.processed ? 'Processed' : 'Processing'}
            </span>
          </div>
        </div>

        {/* Tasks Section */}
        {tasks.length > 0 && (
          <div className="mb-8">
            <h2 className="text-lg font-medium text-gray-900 mb-4">
              Extracted Tasks
              {pendingTasks.length > 0 && (
                <span className="ml-2 text-sm font-normal text-gray-500">
                  ({pendingTasks.length} pending)
                </span>
              )}
            </h2>
            <div className="space-y-3">
              {pendingTasks.map((task) => (
                <TaskCard key={task.id} task={task} onRefresh={refresh} />
              ))}
              {completedTasks.length > 0 && pendingTasks.length > 0 && (
                <div className="border-t border-gray-100 my-4" />
              )}
              {completedTasks.map((task) => (
                <TaskCard key={task.id} task={task} onRefresh={refresh} />
              ))}
            </div>
          </div>
        )}

        {/* Transcript Section */}
        <div>
          <h2 className="text-lg font-medium text-gray-900 mb-4">Transcript</h2>
          <TranscriptViewer transcript={meeting.transcript} />
        </div>
      </div>

      {/* Brain Context Sidebar */}
      <div className="w-80 flex-shrink-0">
        <BrainContext />
      </div>
    </div>
  );
}
