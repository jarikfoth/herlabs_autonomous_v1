'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useMeetingsList } from '@/hooks/useMeeting';
import { useApp } from '@/contexts/AppContext';
import { Meeting } from '@/lib/api';

function formatDate(dateString: string): string {
  const date = new Date(dateString);
  const now = new Date();
  const diff = now.getTime() - date.getTime();
  const days = Math.floor(diff / (1000 * 60 * 60 * 24));

  if (days === 0) {
    return `Today at ${date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
  } else if (days === 1) {
    return `Yesterday at ${date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
  } else if (days < 7) {
    return date.toLocaleDateString([], { weekday: 'long', hour: '2-digit', minute: '2-digit' });
  }
  return date.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function truncateText(text: string, maxLength: number): string {
  if (text.length <= maxLength) return text;
  return text.slice(0, maxLength).trim() + '...';
}

function MeetingCard({ meeting }: { meeting: Meeting }) {
  return (
    <Link
      href={`/meetings/${meeting.id}`}
      className="block p-4 border border-gray-100 rounded-lg hover:border-gray-200 hover:shadow-sm transition-all"
    >
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1 min-w-0">
          <h3 className="font-medium text-gray-900 truncate">
            {meeting.title || 'Untitled Meeting'}
          </h3>
          <p className="mt-1 text-sm text-gray-500 line-clamp-2">
            {truncateText(meeting.transcript, 150)}
          </p>
        </div>
        <div className="flex-shrink-0 text-right">
          <span className="text-xs text-gray-400">
            {formatDate(meeting.created_at)}
          </span>
          <div className="mt-1 flex items-center gap-1">
            <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${
              meeting.processed
                ? 'bg-green-100 text-green-800'
                : 'bg-yellow-100 text-yellow-800'
            }`}>
              {meeting.processed ? 'Processed' : 'Processing'}
            </span>
            <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${
              meeting.source_type === 'real_time'
                ? 'bg-blue-100 text-blue-800'
                : 'bg-gray-100 text-gray-800'
            }`}>
              {meeting.source_type === 'real_time' ? 'Live' : 'Paste'}
            </span>
          </div>
        </div>
      </div>
    </Link>
  );
}

export function MeetingsList() {
  const { meetings, loading, error, pasteTranscript } = useMeetingsList();
  const { showToast } = useApp();
  const [showPasteModal, setShowPasteModal] = useState(false);
  const [pasteText, setPasteText] = useState('');
  const [pasting, setPasting] = useState(false);

  const handlePaste = async () => {
    if (!pasteText.trim()) return;

    setPasting(true);
    try {
      await pasteTranscript(pasteText);
      setPasteText('');
      setShowPasteModal(false);
      showToast('success', 'Transcript uploaded and processing');
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to upload transcript');
    } finally {
      setPasting(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-accent"></div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="text-center py-12">
        <p className="text-red-600">{error}</p>
      </div>
    );
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-semibold text-gray-900">Meetings</h1>
        <button
          onClick={() => setShowPasteModal(true)}
          className="btn-primary"
        >
          Paste Transcript
        </button>
      </div>

      {meetings.length === 0 ? (
        <div className="text-center py-12 border border-dashed border-gray-200 rounded-lg">
          <h3 className="text-lg font-medium text-gray-900 mb-2">No meetings yet</h3>
          <p className="text-gray-500 mb-4">
            Start a recording or paste a transcript to get started.
          </p>
          <button
            onClick={() => setShowPasteModal(true)}
            className="btn-primary"
          >
            Paste Transcript
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          {meetings.map((meeting) => (
            <MeetingCard key={meeting.id} meeting={meeting} />
          ))}
        </div>
      )}

      {/* Paste Modal */}
      {showPasteModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
          <div className="bg-white rounded-lg shadow-xl w-full max-w-2xl mx-4">
            <div className="flex items-center justify-between p-4 border-b border-gray-100">
              <h2 className="text-lg font-semibold">Paste Transcript</h2>
              <button
                onClick={() => setShowPasteModal(false)}
                className="text-gray-400 hover:text-gray-600"
              >
                <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
            <div className="p-4">
              <textarea
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                placeholder="Paste your meeting transcript here..."
                className="w-full h-64 input resize-none"
                autoFocus
              />
            </div>
            <div className="flex justify-end gap-3 p-4 border-t border-gray-100">
              <button
                onClick={() => setShowPasteModal(false)}
                className="btn-secondary"
              >
                Cancel
              </button>
              <button
                onClick={handlePaste}
                disabled={!pasteText.trim() || pasting}
                className="btn-primary disabled:opacity-50"
              >
                {pasting ? 'Uploading...' : 'Upload'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
