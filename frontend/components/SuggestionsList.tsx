'use client';

import { useState, useEffect, useCallback } from 'react';
import { Suggestion, suggestionApi } from '@/lib/api';
import { useApp } from '@/contexts/AppContext';
import { SuggestionCard } from './SuggestionCard';

export function SuggestionsList() {
  const { showToast } = useApp();
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<string>('all');

  const loadSuggestions = useCallback(async () => {
    setLoading(true);
    try {
      const data = await suggestionApi.list(filter === 'all' ? undefined : filter);
      setSuggestions(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load suggestions');
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    loadSuggestions();
  }, [loadSuggestions]);

  const statusCounts = {
    all: suggestions.length,
    pending: suggestions.filter(s => s.status === 'pending').length,
    in_progress: suggestions.filter(s => s.status === 'in_progress').length,
    ready: suggestions.filter(s => s.status === 'ready').length,
    merged: suggestions.filter(s => s.status === 'merged').length,
    rejected: suggestions.filter(s => s.status === 'rejected').length,
  };

  if (loading && suggestions.length === 0) {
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

  const filteredSuggestions = filter === 'all'
    ? suggestions
    : suggestions.filter(s => s.status === filter);

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-semibold text-gray-900">Suggestions</h1>
      </div>

      {/* Filter tabs */}
      <div className="flex gap-1 mb-6 border-b border-gray-100">
        {(['all', 'pending', 'in_progress', 'ready', 'merged', 'rejected'] as const).map((status) => (
          <button
            key={status}
            onClick={() => setFilter(status)}
            className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
              filter === status
                ? 'border-accent text-accent'
                : 'border-transparent text-gray-500 hover:text-gray-700'
            }`}
          >
            {status === 'all' ? 'All' : status.replace('_', ' ')}
            {statusCounts[status] > 0 && (
              <span className="ml-1.5 px-1.5 py-0.5 text-xs rounded-full bg-gray-100">
                {statusCounts[status]}
              </span>
            )}
          </button>
        ))}
      </div>

      {filteredSuggestions.length === 0 ? (
        <div className="text-center py-12 border border-dashed border-gray-200 rounded-lg">
          <h3 className="text-lg font-medium text-gray-900 mb-2">
            No {filter === 'all' ? '' : filter.replace('_', ' ')} suggestions
          </h3>
          <p className="text-gray-500">
            {filter === 'all'
              ? 'Suggestions will appear when tasks are matched to projects.'
              : 'No suggestions with this status yet.'}
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {filteredSuggestions.map((suggestion) => (
            <SuggestionCard
              key={suggestion.id}
              suggestion={suggestion}
              onRefresh={loadSuggestions}
            />
          ))}
        </div>
      )}
    </div>
  );
}
