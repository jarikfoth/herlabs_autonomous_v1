'use client';

import { useAuth } from '@/contexts/AuthContext';
import { Navigation } from '@/components/Navigation';
import { MeetingsList } from '@/components/MeetingsList';
import { RecordingToggle } from '@/components/RecordingToggle';
import { ToastContainer } from '@/components/Toast';
import { redirect } from 'next/navigation';

export default function HomePage() {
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
        <MeetingsList />
      </main>
      <RecordingToggle />
      <ToastContainer />
    </div>
  );
}
