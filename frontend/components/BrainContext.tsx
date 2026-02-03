'use client';

import { useBrain } from '@/hooks/useBrain';

export function BrainContext() {
  const { dashboard, loading, error } = useBrain();

  if (loading) {
    return (
      <div className="p-4 border border-gray-100 rounded-lg">
        <div className="animate-pulse space-y-4">
          <div className="h-4 bg-gray-100 rounded w-1/2"></div>
          <div className="h-3 bg-gray-100 rounded"></div>
          <div className="h-3 bg-gray-100 rounded w-3/4"></div>
        </div>
      </div>
    );
  }

  if (error || !dashboard) {
    return (
      <div className="p-4 border border-gray-100 rounded-lg">
        <p className="text-sm text-gray-500">Brain context unavailable</p>
      </div>
    );
  }

  const severityColors = {
    low: 'bg-gray-100 text-gray-600',
    medium: 'bg-yellow-100 text-yellow-700',
    high: 'bg-orange-100 text-orange-700',
    critical: 'bg-red-100 text-red-700',
  };

  const trajectoryIcons: Record<string, string> = {
    accelerating: '↗',
    steady: '→',
    pivoting: '↺',
    decelerating: '↘',
    uncertain: '?',
  };

  return (
    <div className="space-y-4">
      <div className="p-4 border border-gray-100 rounded-lg">
        <h3 className="text-sm font-medium text-gray-900 mb-3">Company Brain</h3>

        {/* Trajectory */}
        <div className="mb-4">
          <div className="flex items-center gap-2 text-sm">
            <span className="text-lg">{trajectoryIcons[dashboard.trajectory.direction] || '?'}</span>
            <span className="capitalize text-gray-700">{dashboard.trajectory.direction}</span>
            <span className="text-gray-400 text-xs">
              ({Math.round(dashboard.trajectory.confidence * 100)}% confidence)
            </span>
          </div>
        </div>

        {/* Active Themes */}
        {dashboard.active_themes.length > 0 && (
          <div className="mb-4">
            <h4 className="text-xs font-medium text-gray-500 uppercase tracking-wider mb-2">
              Active Themes
            </h4>
            <div className="space-y-2">
              {dashboard.active_themes.slice(0, 3).map((theme) => (
                <div
                  key={theme.id}
                  className="p-2 bg-accent-light rounded text-sm"
                >
                  <div className="font-medium text-accent">{theme.label}</div>
                  <div className="text-xs text-gray-600 mt-1 line-clamp-2">
                    {theme.summary}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Tensions */}
        {dashboard.top_tensions.length > 0 && (
          <div>
            <h4 className="text-xs font-medium text-gray-500 uppercase tracking-wider mb-2">
              Active Tensions
            </h4>
            <div className="space-y-2">
              {dashboard.top_tensions.slice(0, 3).map((tension) => (
                <div
                  key={tension.id}
                  className="p-2 bg-gray-50 rounded text-sm"
                >
                  <div className="flex items-center gap-2">
                    <span className={`inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium ${severityColors[tension.severity]}`}>
                      {tension.severity}
                    </span>
                    <span className="text-gray-700 line-clamp-1">{tension.description}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Recent Decisions */}
      {dashboard.recent_decisions.length > 0 && (
        <div className="p-4 border border-gray-100 rounded-lg">
          <h3 className="text-sm font-medium text-gray-900 mb-3">Recent Decisions</h3>
          <div className="space-y-2">
            {dashboard.recent_decisions.slice(0, 5).map((decision) => (
              <div key={decision.id} className="text-sm">
                <div className="text-gray-700 line-clamp-2">{decision.title}</div>
                <div className="text-xs text-gray-400 mt-0.5">
                  {new Date(decision.timestamp).toLocaleDateString()}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
