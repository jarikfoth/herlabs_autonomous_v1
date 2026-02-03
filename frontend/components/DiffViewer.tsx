'use client';

import { useState, useEffect } from 'react';
import { suggestionApi, DiffResult } from '@/lib/api';

interface DiffViewerProps {
  suggestionId: string;
  onClose: () => void;
}

export function DiffViewer({ suggestionId, onClose }: DiffViewerProps) {
  const [diff, setDiff] = useState<DiffResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    suggestionApi.getDiff(suggestionId)
      .then(setDiff)
      .catch(err => setError(err instanceof Error ? err.message : 'Failed to load diff'))
      .finally(() => setLoading(false));
  }, [suggestionId]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="bg-white rounded-lg shadow-xl w-full max-w-4xl mx-4 max-h-[90vh] flex flex-col">
        <div className="flex items-center justify-between p-4 border-b border-gray-100">
          <div>
            <h2 className="text-lg font-semibold">Code Changes</h2>
            {diff && (
              <p className="text-sm text-gray-500">
                {diff.files_changed} files changed, {' '}
                <span className="text-green-600">+{diff.additions}</span>
                {' / '}
                <span className="text-red-600">-{diff.deletions}</span>
              </p>
            )}
          </div>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-gray-600"
          >
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4">
          {loading && (
            <div className="flex items-center justify-center py-12">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-accent"></div>
            </div>
          )}

          {error && (
            <div className="text-center py-12">
              <p className="text-red-600">{error}</p>
            </div>
          )}

          {diff && diff.files.length === 0 && (
            <div className="text-center py-12">
              <p className="text-gray-500">No changes to display</p>
            </div>
          )}

          {diff && diff.files.length > 0 && (
            <div className="space-y-6">
              {diff.files.map((file, index) => (
                <div key={index} className="border border-gray-200 rounded-lg overflow-hidden">
                  <div className="flex items-center justify-between px-4 py-2 bg-gray-50 border-b border-gray-200">
                    <span className="font-mono text-sm text-gray-700">{file.path}</span>
                    <span className={`text-xs font-medium px-2 py-0.5 rounded ${
                      file.status === 'added'
                        ? 'bg-green-100 text-green-700'
                        : file.status === 'deleted'
                        ? 'bg-red-100 text-red-700'
                        : 'bg-yellow-100 text-yellow-700'
                    }`}>
                      {file.status}
                    </span>
                  </div>
                  <pre className="p-4 text-xs overflow-x-auto bg-gray-900 text-gray-100">
                    <code>
                      {file.diff.split('\n').map((line, i) => (
                        <div
                          key={i}
                          className={`${
                            line.startsWith('+') && !line.startsWith('+++')
                              ? 'bg-green-900/30 text-green-300'
                              : line.startsWith('-') && !line.startsWith('---')
                              ? 'bg-red-900/30 text-red-300'
                              : line.startsWith('@@')
                              ? 'text-blue-300'
                              : ''
                          }`}
                        >
                          {line}
                        </div>
                      ))}
                    </code>
                  </pre>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="flex justify-end gap-3 p-4 border-t border-gray-100">
          <button onClick={onClose} className="btn-secondary">
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
