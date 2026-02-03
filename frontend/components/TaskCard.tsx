'use client';

import { useState, useEffect } from 'react';
import { AgentTask, Project, projectApi, suggestionApi } from '@/lib/api';
import { useApp } from '@/contexts/AppContext';

interface TaskCardProps {
  task: AgentTask;
  onRefresh?: () => void;
}

export function TaskCard({ task, onRefresh }: TaskCardProps) {
  const { showToast } = useApp();
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProject, setSelectedProject] = useState<string>(task.suggested_project_id || '');
  const [generating, setGenerating] = useState(false);
  const [showProjectPicker, setShowProjectPicker] = useState(false);

  useEffect(() => {
    projectApi.list().then(setProjects).catch((err) => {
      console.error('Failed to load projects:', err);
    });
  }, []);

  const handleGeneratePrompt = async () => {
    if (!selectedProject) {
      setShowProjectPicker(true);
      return;
    }

    setGenerating(true);
    try {
      const suggestion = await suggestionApi.generate(task.id, selectedProject);
      showToast('success', `Suggestion "${suggestion.title}" created`);
      onRefresh?.();
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to generate suggestion');
    } finally {
      setGenerating(false);
    }
  };

  const statusColors = {
    pending: 'bg-yellow-100 text-yellow-800',
    in_progress: 'bg-blue-100 text-blue-800',
    completed: 'bg-green-100 text-green-800',
    rejected: 'bg-red-100 text-red-800',
  };

  return (
    <div className={`p-4 border rounded-lg ${task.status === 'completed' ? 'border-gray-100 bg-gray-50' : 'border-gray-200'}`}>
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <h3 className={`font-medium ${task.status === 'completed' ? 'text-gray-500' : 'text-gray-900'}`}>
              {task.title}
            </h3>
            <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${statusColors[task.status]}`}>
              {task.status.replace('_', ' ')}
            </span>
          </div>
          <p className={`mt-1 text-sm ${task.status === 'completed' ? 'text-gray-400' : 'text-gray-600'}`}>
            {task.description}
          </p>
          {task.suggested_prompt && (
            <details className="mt-3">
              <summary className="text-xs text-gray-500 cursor-pointer hover:text-gray-700">
                View suggested prompt
              </summary>
              <pre className="mt-2 p-3 bg-gray-50 rounded text-xs text-gray-600 overflow-x-auto whitespace-pre-wrap">
                {task.suggested_prompt}
              </pre>
            </details>
          )}
        </div>

        {task.status === 'pending' && (
          <div className="flex-shrink-0">
            {showProjectPicker ? (
              <div className="flex items-center gap-2">
                <select
                  value={selectedProject}
                  onChange={(e) => setSelectedProject(e.target.value)}
                  className="input text-sm py-1"
                >
                  <option value="">Select project...</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
                <button
                  onClick={handleGeneratePrompt}
                  disabled={!selectedProject || generating}
                  className="btn-primary text-sm py-1 disabled:opacity-50"
                >
                  {generating ? '...' : 'Go'}
                </button>
                <button
                  onClick={() => setShowProjectPicker(false)}
                  className="text-gray-400 hover:text-gray-600"
                >
                  <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                  </svg>
                </button>
              </div>
            ) : (
              <button
                onClick={handleGeneratePrompt}
                disabled={generating}
                className="btn-primary text-sm"
              >
                {generating ? 'Generating...' : 'Generate Prompt'}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
