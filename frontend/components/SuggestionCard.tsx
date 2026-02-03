'use client';

import { useState } from 'react';
import { Suggestion, suggestionApi } from '@/lib/api';
import { useApp } from '@/contexts/AppContext';
import { DiffViewer } from './DiffViewer';

interface SuggestionCardProps {
  suggestion: Suggestion;
  onRefresh: () => void;
}

export function SuggestionCard({ suggestion, onRefresh }: SuggestionCardProps) {
  const { showToast } = useApp();
  const [showDiff, setShowDiff] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [approving, setApproving] = useState(false);
  const [rejecting, setRejecting] = useState(false);

  const statusColors = {
    pending: 'badge-pending',
    in_progress: 'badge-in-progress',
    ready: 'badge-ready',
    merged: 'badge-merged',
    rejected: 'badge-rejected',
  };

  const handleExecute = async () => {
    setExecuting(true);
    try {
      await suggestionApi.execute(suggestion.id);
      showToast('success', 'Execution started');
      onRefresh();
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to execute');
    } finally {
      setExecuting(false);
    }
  };

  const handleApprove = async () => {
    setApproving(true);
    try {
      const result = await suggestionApi.approve(suggestion.id);
      showToast('success', `Merged! Commit: ${result.commit_sha.slice(0, 7)}`);
      onRefresh();
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to merge');
    } finally {
      setApproving(false);
    }
  };

  const handleReject = async () => {
    if (!confirm('Are you sure you want to reject this suggestion?')) return;

    setRejecting(true);
    try {
      await suggestionApi.reject(suggestion.id);
      showToast('info', 'Suggestion rejected');
      onRefresh();
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to reject');
    } finally {
      setRejecting(false);
    }
  };

  return (
    <>
      <div className="p-4 border border-gray-100 rounded-lg hover:border-gray-200 transition-colors">
        <div className="flex items-start justify-between gap-4">
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2">
              <h3 className="font-medium text-gray-900">{suggestion.title}</h3>
              <span className={`badge ${statusColors[suggestion.status]}`}>
                {suggestion.status.replace('_', ' ')}
              </span>
              <span className="badge bg-gray-100 text-gray-600">
                {suggestion.change_type}
              </span>
            </div>
            <p className="text-sm text-gray-600 mt-1 line-clamp-2">
              {suggestion.summary}
            </p>

            {suggestion.affected_areas.length > 0 && (
              <div className="flex flex-wrap gap-1 mt-2">
                {suggestion.affected_areas.map((area, i) => (
                  <span
                    key={i}
                    className="inline-flex items-center px-2 py-0.5 rounded text-xs bg-blue-50 text-blue-700"
                  >
                    {area}
                  </span>
                ))}
              </div>
            )}

            {suggestion.brain_context && (
              <details className="mt-3">
                <summary className="text-xs text-gray-500 cursor-pointer hover:text-gray-700">
                  Brain context used
                </summary>
                <div className="mt-2 p-3 bg-gray-50 rounded text-xs space-y-2">
                  {suggestion.brain_context.themes.length > 0 && (
                    <div>
                      <span className="font-medium text-gray-700">Themes:</span>
                      <span className="text-gray-600 ml-1">
                        {suggestion.brain_context.themes.map(t => t.label).join(', ')}
                      </span>
                    </div>
                  )}
                  {suggestion.brain_context.tensions.length > 0 && (
                    <div>
                      <span className="font-medium text-gray-700">Tensions:</span>
                      <span className="text-gray-600 ml-1">
                        {suggestion.brain_context.tensions.map(t => t.description).join('; ')}
                      </span>
                    </div>
                  )}
                  {suggestion.brain_context.related_decisions.length > 0 && (
                    <div>
                      <span className="font-medium text-gray-700">Decisions:</span>
                      <span className="text-gray-600 ml-1">
                        {suggestion.brain_context.related_decisions.map(d => d.title).join('; ')}
                      </span>
                    </div>
                  )}
                </div>
              </details>
            )}
          </div>

          <div className="flex-shrink-0 flex items-center gap-2">
            {suggestion.status === 'pending' && (
              <button
                onClick={handleExecute}
                disabled={executing}
                className="btn-primary text-sm"
              >
                {executing ? 'Starting...' : 'Execute'}
              </button>
            )}

            {suggestion.status === 'ready' && (
              <>
                <button
                  onClick={() => setShowDiff(true)}
                  className="btn-secondary text-sm"
                >
                  View Diff
                </button>
                <button
                  onClick={handleApprove}
                  disabled={approving}
                  className="btn-primary text-sm"
                >
                  {approving ? 'Merging...' : 'Approve'}
                </button>
              </>
            )}

            {suggestion.status === 'in_progress' && (
              <span className="text-sm text-gray-500">
                Executing...
              </span>
            )}

            {['pending', 'ready'].includes(suggestion.status) && (
              <button
                onClick={handleReject}
                disabled={rejecting}
                className="text-sm text-gray-500 hover:text-red-600"
              >
                {rejecting ? '...' : 'Reject'}
              </button>
            )}
          </div>
        </div>

        <div className="flex items-center gap-4 mt-3 pt-3 border-t border-gray-100 text-xs text-gray-400">
          <span>Created {new Date(suggestion.created_at).toLocaleString()}</span>
          {suggestion.branch_name && (
            <span className="font-mono bg-gray-100 px-1.5 py-0.5 rounded">
              {suggestion.branch_name}
            </span>
          )}
        </div>
      </div>

      {showDiff && (
        <DiffViewer
          suggestionId={suggestion.id}
          onClose={() => setShowDiff(false)}
        />
      )}
    </>
  );
}
