'use client';

import { useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '@/contexts/AuthContext';

export default function LoginPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const setupOrg = searchParams.get('setup') === 'org';

  const { user, organization, signIn, signUp, createOrganization, joinOrganization, error } = useAuth();

  const [mode, setMode] = useState<'login' | 'signup' | 'create-org' | 'join-org'>(
    setupOrg && user ? 'create-org' : 'login'
  );
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [orgName, setOrgName] = useState('');
  const [inviteCode, setInviteCode] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [loading, setLoading] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  // Redirect if already authenticated with org
  if (user && organization) {
    router.push('/');
    return null;
  }

  // Show org setup if user is authenticated but has no org
  if (user && !organization && mode !== 'create-org' && mode !== 'join-org') {
    setMode('create-org');
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setLocalError(null);

    try {
      if (mode === 'login') {
        await signIn(email, password);
      } else if (mode === 'signup') {
        await signUp(email, password);
      } else if (mode === 'create-org') {
        await createOrganization(orgName);
        router.push('/');
      } else if (mode === 'join-org') {
        await joinOrganization(inviteCode, displayName || undefined);
        router.push('/');
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'An error occurred');
    } finally {
      setLoading(false);
    }
  };

  const displayError = localError || error;

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50 py-12 px-4 sm:px-6 lg:px-8">
      <div className="max-w-md w-full space-y-8">
        <div className="text-center">
          <h1 className="text-3xl font-bold text-gray-900">Intelligence Hub</h1>
          <p className="mt-2 text-sm text-gray-600">
            Meeting-first code suggestions, enriched by company brain
          </p>
        </div>

        <div className="bg-white p-8 rounded-lg shadow-sm border border-gray-100">
          {!user ? (
            // Auth form
            <>
              <div className="flex mb-6 border-b border-gray-100">
                <button
                  type="button"
                  onClick={() => setMode('login')}
                  className={`flex-1 pb-3 text-sm font-medium border-b-2 -mb-px ${
                    mode === 'login'
                      ? 'border-accent text-accent'
                      : 'border-transparent text-gray-500'
                  }`}
                >
                  Sign in
                </button>
                <button
                  type="button"
                  onClick={() => setMode('signup')}
                  className={`flex-1 pb-3 text-sm font-medium border-b-2 -mb-px ${
                    mode === 'signup'
                      ? 'border-accent text-accent'
                      : 'border-transparent text-gray-500'
                  }`}
                >
                  Create account
                </button>
              </div>

              <form onSubmit={handleSubmit} className="space-y-4">
                <div>
                  <label htmlFor="email" className="block text-sm font-medium text-gray-700">
                    Email
                  </label>
                  <input
                    id="email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    required
                    className="input w-full mt-1"
                    placeholder="you@example.com"
                  />
                </div>

                <div>
                  <label htmlFor="password" className="block text-sm font-medium text-gray-700">
                    Password
                  </label>
                  <input
                    id="password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                    minLength={6}
                    className="input w-full mt-1"
                    placeholder="••••••••"
                  />
                </div>

                {displayError && (
                  <div className="text-sm text-red-600 bg-red-50 p-3 rounded">
                    {displayError}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={loading}
                  className="btn-primary w-full disabled:opacity-50"
                >
                  {loading
                    ? 'Loading...'
                    : mode === 'login'
                    ? 'Sign in'
                    : 'Create account'}
                </button>
              </form>
            </>
          ) : (
            // Org setup form
            <>
              <h2 className="text-lg font-semibold text-gray-900 mb-4">
                Set up your organization
              </h2>

              <div className="flex mb-6 border-b border-gray-100">
                <button
                  type="button"
                  onClick={() => setMode('create-org')}
                  className={`flex-1 pb-3 text-sm font-medium border-b-2 -mb-px ${
                    mode === 'create-org'
                      ? 'border-accent text-accent'
                      : 'border-transparent text-gray-500'
                  }`}
                >
                  Create new
                </button>
                <button
                  type="button"
                  onClick={() => setMode('join-org')}
                  className={`flex-1 pb-3 text-sm font-medium border-b-2 -mb-px ${
                    mode === 'join-org'
                      ? 'border-accent text-accent'
                      : 'border-transparent text-gray-500'
                  }`}
                >
                  Join existing
                </button>
              </div>

              <form onSubmit={handleSubmit} className="space-y-4">
                {mode === 'create-org' ? (
                  <div>
                    <label htmlFor="orgName" className="block text-sm font-medium text-gray-700">
                      Organization name
                    </label>
                    <input
                      id="orgName"
                      type="text"
                      value={orgName}
                      onChange={(e) => setOrgName(e.target.value)}
                      required
                      className="input w-full mt-1"
                      placeholder="My Company"
                    />
                  </div>
                ) : (
                  <>
                    <div>
                      <label htmlFor="inviteCode" className="block text-sm font-medium text-gray-700">
                        Invite code
                      </label>
                      <input
                        id="inviteCode"
                        type="text"
                        value={inviteCode}
                        onChange={(e) => setInviteCode(e.target.value)}
                        required
                        className="input w-full mt-1 font-mono"
                        placeholder="abc123"
                      />
                    </div>

                    <div>
                      <label htmlFor="displayName" className="block text-sm font-medium text-gray-700">
                        Your display name (optional)
                      </label>
                      <input
                        id="displayName"
                        type="text"
                        value={displayName}
                        onChange={(e) => setDisplayName(e.target.value)}
                        className="input w-full mt-1"
                        placeholder="John Doe"
                      />
                    </div>
                  </>
                )}

                {displayError && (
                  <div className="text-sm text-red-600 bg-red-50 p-3 rounded">
                    {displayError}
                  </div>
                )}

                <button
                  type="submit"
                  disabled={loading}
                  className="btn-primary w-full disabled:opacity-50"
                >
                  {loading
                    ? 'Loading...'
                    : mode === 'create-org'
                    ? 'Create organization'
                    : 'Join organization'}
                </button>
              </form>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
