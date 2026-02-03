'use client';

import { useState, useEffect, useCallback } from 'react';
import { Project, projectApi } from '@/lib/api';
import { useApp } from '@/contexts/AppContext';

export function ProjectsList() {
  const { showToast } = useApp();
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showAddModal, setShowAddModal] = useState(false);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    try {
      const data = await projectApi.list();
      setProjects(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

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
        <h1 className="text-2xl font-semibold text-gray-900">Projects</h1>
        <button
          onClick={() => setShowAddModal(true)}
          className="btn-primary"
        >
          Add Project
        </button>
      </div>

      {projects.length === 0 ? (
        <div className="text-center py-12 border border-dashed border-gray-200 rounded-lg">
          <h3 className="text-lg font-medium text-gray-900 mb-2">No projects linked</h3>
          <p className="text-gray-500 mb-4">
            Add a project to enable auto-suggestions from meeting tasks.
          </p>
          <button
            onClick={() => setShowAddModal(true)}
            className="btn-primary"
          >
            Add Project
          </button>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {projects.map((project) => (
            <ProjectCard key={project.id} project={project} onRefresh={loadProjects} />
          ))}
        </div>
      )}

      {showAddModal && (
        <AddProjectModal
          onClose={() => setShowAddModal(false)}
          onSuccess={() => {
            setShowAddModal(false);
            loadProjects();
            showToast('success', 'Project added');
          }}
        />
      )}
    </div>
  );
}

function ProjectCard({ project, onRefresh }: { project: Project; onRefresh: () => void }) {
  const { showToast } = useApp();
  const [reindexing, setReindexing] = useState(false);

  const handleReindex = async () => {
    setReindexing(true);
    try {
      await projectApi.reindex(project.id);
      showToast('success', 'Project re-indexed');
      onRefresh();
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to reindex');
    } finally {
      setReindexing(false);
    }
  };

  return (
    <div className="p-4 border border-gray-100 rounded-lg hover:border-gray-200 transition-colors">
      <div className="flex items-start justify-between">
        <div>
          <h3 className="font-medium text-gray-900">{project.name}</h3>
          <p className="text-sm text-gray-500 mt-1 truncate max-w-[200px]">
            {project.path}
          </p>
        </div>
        {project.auto_suggest && (
          <span className="badge bg-green-100 text-green-800">Auto</span>
        )}
      </div>

      {project.description && (
        <p className="text-sm text-gray-600 mt-2 line-clamp-2">
          {project.description}
        </p>
      )}

      {project.keywords && project.keywords.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-3">
          {project.keywords.map((kw, i) => (
            <span
              key={i}
              className="inline-flex items-center px-2 py-0.5 rounded text-xs bg-gray-100 text-gray-600"
            >
              {kw}
            </span>
          ))}
        </div>
      )}

      <div className="flex items-center justify-between mt-4 pt-3 border-t border-gray-100">
        <span className="text-xs text-gray-400">
          {project.indexed_at
            ? `Indexed ${new Date(project.indexed_at).toLocaleDateString()}`
            : 'Not indexed'}
        </span>
        <button
          onClick={handleReindex}
          disabled={reindexing}
          className="text-xs text-accent hover:text-accent-hover"
        >
          {reindexing ? 'Indexing...' : 'Re-index'}
        </button>
      </div>
    </div>
  );
}

function AddProjectModal({ onClose, onSuccess }: { onClose: () => void; onSuccess: () => void }) {
  const { showToast } = useApp();
  const [name, setName] = useState('');
  const [path, setPath] = useState('');
  const [repoUrl, setRepoUrl] = useState('');
  const [description, setDescription] = useState('');
  const [keywords, setKeywords] = useState('');
  const [autoSuggest, setAutoSuggest] = useState(true);
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;

    setSaving(true);
    try {
      const project = await projectApi.create({
        name: name.trim(),
        path: path.trim() || undefined,
        repo_url: repoUrl.trim() || undefined,
        description: description.trim() || undefined,
      });

      // Link with keywords
      const keywordList = keywords.split(',').map(k => k.trim()).filter(Boolean);
      if (keywordList.length > 0 || autoSuggest) {
        await projectApi.link(project.id, keywordList, autoSuggest);
      }

      onSuccess();
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to add project');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="bg-white rounded-lg shadow-xl w-full max-w-md mx-4">
        <form onSubmit={handleSubmit}>
          <div className="flex items-center justify-between p-4 border-b border-gray-100">
            <h2 className="text-lg font-semibold">Add Project</h2>
            <button
              type="button"
              onClick={onClose}
              className="text-gray-400 hover:text-gray-600"
            >
              <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <div className="p-4 space-y-4">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Name *
              </label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="input w-full"
                placeholder="My Project"
                required
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Local Path
              </label>
              <input
                type="text"
                value={path}
                onChange={(e) => setPath(e.target.value)}
                className="input w-full"
                placeholder="/path/to/project"
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                GitHub URL
              </label>
              <input
                type="text"
                value={repoUrl}
                onChange={(e) => setRepoUrl(e.target.value)}
                className="input w-full"
                placeholder="https://github.com/user/repo"
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Description
              </label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="input w-full resize-none h-20"
                placeholder="What this project is about..."
              />
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Keywords (comma-separated)
              </label>
              <input
                type="text"
                value={keywords}
                onChange={(e) => setKeywords(e.target.value)}
                className="input w-full"
                placeholder="api, backend, users"
              />
              <p className="text-xs text-gray-500 mt-1">
                Tasks mentioning these keywords will auto-match to this project
              </p>
            </div>

            <div className="flex items-center gap-2">
              <input
                type="checkbox"
                id="autoSuggest"
                checked={autoSuggest}
                onChange={(e) => setAutoSuggest(e.target.checked)}
                className="rounded border-gray-300 text-accent focus:ring-accent"
              />
              <label htmlFor="autoSuggest" className="text-sm text-gray-700">
                Enable auto-suggestions
              </label>
            </div>
          </div>

          <div className="flex justify-end gap-3 p-4 border-t border-gray-100">
            <button
              type="button"
              onClick={onClose}
              className="btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={!name.trim() || saving}
              className="btn-primary disabled:opacity-50"
            >
              {saving ? 'Adding...' : 'Add Project'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
