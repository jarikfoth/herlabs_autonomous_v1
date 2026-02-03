'use client';

import { useState, useCallback } from 'react';
import { useApp } from '@/contexts/AppContext';
import { useWebSocket, useAudioRecording } from '@/hooks/useApi';

export function RecordingToggle() {
  const { isRecording, setRecording, showToast } = useApp();
  const [connecting, setConnecting] = useState(false);
  const { connected, connect, disconnect, send } = useWebSocket('/ws/transcribe', {
    onMessage: (data) => {
      // Handle transcription chunks
      console.log('Transcription:', data);
    },
    onError: () => {
      showToast('error', 'Connection error');
      setRecording(false);
    },
    onClose: () => {
      setRecording(false);
    },
    autoReconnect: true,
  });

  const { recording: audioRecording, start: startAudio, stop: stopAudio } = useAudioRecording();

  const handleToggle = useCallback(async () => {
    if (isRecording) {
      // Stop recording
      stopAudio();
      disconnect();
      setRecording(false);
      showToast('info', 'Recording stopped');
    } else {
      // Start recording
      setConnecting(true);
      try {
        await connect();
        await startAudio((chunk) => {
          // Send audio chunk via WebSocket
          send({
            type: 'audio',
            timestamp: chunk.timestamp,
            audio: Array.from(new Uint8Array(chunk.audio)),
          });
        });
        setRecording(true);
        showToast('success', 'Recording started');
      } catch (err) {
        showToast('error', err instanceof Error ? err.message : 'Failed to start recording');
      } finally {
        setConnecting(false);
      }
    }
  }, [isRecording, connect, disconnect, startAudio, stopAudio, send, setRecording, showToast]);

  return (
    <button
      onClick={handleToggle}
      disabled={connecting}
      className={`fixed bottom-6 right-6 w-14 h-14 rounded-full shadow-lg flex items-center justify-center transition-all ${
        isRecording
          ? 'bg-red-500 hover:bg-red-600 text-white'
          : 'bg-accent hover:bg-accent-hover text-white'
      } ${connecting ? 'opacity-50 cursor-not-allowed' : ''}`}
      title={isRecording ? 'Stop recording' : 'Start recording'}
    >
      {connecting ? (
        <div className="animate-spin rounded-full h-6 w-6 border-2 border-white border-t-transparent" />
      ) : isRecording ? (
        <svg className="w-6 h-6" fill="currentColor" viewBox="0 0 24 24">
          <rect x="6" y="6" width="12" height="12" rx="1" />
        </svg>
      ) : (
        <svg className="w-6 h-6" fill="currentColor" viewBox="0 0 24 24">
          <path d="M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3z" />
          <path d="M17 11c0 2.76-2.24 5-5 5s-5-2.24-5-5H5c0 3.53 2.61 6.43 6 6.92V21h2v-3.08c3.39-.49 6-3.39 6-6.92h-2z" />
        </svg>
      )}
      {isRecording && (
        <span className="absolute -top-1 -right-1 w-3 h-3 bg-red-500 rounded-full animate-pulse" />
      )}
    </button>
  );
}
