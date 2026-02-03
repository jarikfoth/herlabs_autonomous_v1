'use client';

import { useState } from 'react';
import { useAuth } from '@/contexts/AuthContext';
import { useApp } from '@/contexts/AppContext';

export function TeamSettings() {
  const { organization, members, regenerateInviteCode } = useAuth();
  const { showToast } = useApp();
  const [regenerating, setRegenerating] = useState(false);
  const [copied, setCopied] = useState(false);

  if (!organization) return null;

  const handleCopyInvite = async () => {
    await navigator.clipboard.writeText(organization.invite_code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleRegenerate = async () => {
    if (!confirm('This will invalidate the current invite code. Continue?')) return;

    setRegenerating(true);
    try {
      const newCode = await regenerateInviteCode();
      showToast('success', `New invite code: ${newCode}`);
    } catch (err) {
      showToast('error', err instanceof Error ? err.message : 'Failed to regenerate');
    } finally {
      setRegenerating(false);
    }
  };

  const roleColors = {
    owner: 'bg-purple-100 text-purple-800',
    admin: 'bg-blue-100 text-blue-800',
    member: 'bg-gray-100 text-gray-800',
  };

  return (
    <div className="space-y-6">
      <div className="p-4 border border-gray-100 rounded-lg">
        <h3 className="text-lg font-medium text-gray-900 mb-4">Organization</h3>

        <div className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-gray-500 mb-1">
              Name
            </label>
            <p className="text-gray-900">{organization.name}</p>
          </div>

          <div>
            <label className="block text-sm font-medium text-gray-500 mb-1">
              Invite Code
            </label>
            <div className="flex items-center gap-2">
              <code className="flex-1 px-3 py-2 bg-gray-50 rounded font-mono text-sm">
                {organization.invite_code}
              </code>
              <button
                onClick={handleCopyInvite}
                className="btn-secondary text-sm"
              >
                {copied ? 'Copied!' : 'Copy'}
              </button>
              <button
                onClick={handleRegenerate}
                disabled={regenerating}
                className="text-sm text-gray-500 hover:text-gray-700"
              >
                {regenerating ? '...' : 'Regenerate'}
              </button>
            </div>
            <p className="text-xs text-gray-500 mt-1">
              Share this code with teammates to invite them
            </p>
          </div>
        </div>
      </div>

      <div className="p-4 border border-gray-100 rounded-lg">
        <h3 className="text-lg font-medium text-gray-900 mb-4">
          Team Members
          <span className="ml-2 text-sm font-normal text-gray-500">
            ({members.length})
          </span>
        </h3>

        <div className="space-y-3">
          {members.map((member) => (
            <div
              key={member.id}
              className="flex items-center justify-between py-2"
            >
              <div>
                <p className="text-sm font-medium text-gray-900">
                  {member.display_name || 'Unnamed Member'}
                </p>
                <p className="text-xs text-gray-500">
                  Joined {new Date(member.created_at).toLocaleDateString()}
                </p>
              </div>
              <span className={`badge ${roleColors[member.role]}`}>
                {member.role}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
