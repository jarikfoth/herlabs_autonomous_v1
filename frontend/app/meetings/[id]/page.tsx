'use client';

import { useParams } from 'next/navigation';
import { useAuth } from '@/contexts/AuthContext';
import { Navigation } from '@/components/Navigation';
import { MeetingView } from '@/components/MeetingView';
import { RecordingToggle } from '@/components/RecordingToggle';
import { ToastContainer } from '@/components/Toast';
import { redirect } from 'next/navigation';
import Link from 'next/link';

export default function MeetingPage() {
  const params = useParams();
  const meetingId = params.id as string;
  const { user, organization, loading } = useAuth();

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-accent"></div>
      </div>
    );
  }

  if (!user) {
    redirect('/login');
  }

  if (!organization) {
    redirect('/login?setup=org');
  }

  return (
    <div className="min-h-screen bg-white">
      <Navigation />
      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <Link
          href="/"
          className="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-700 mb-4"
        >
          <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
          </svg>
          Back to meetings
        </Link>
        <MeetingView meetingId={meetingId} />
      </main>
      <RecordingToggle />
      <ToastContainer />
    </div>
  );
}
