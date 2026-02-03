'use client';

import { useState } from 'react';

interface TranscriptViewerProps {
  transcript: string;
}

export function TranscriptViewer({ transcript }: TranscriptViewerProps) {
  const [expanded, setExpanded] = useState(false);

  // Parse transcript into lines/segments
  const lines = transcript.split('\n').filter(line => line.trim());
  const displayLines = expanded ? lines : lines.slice(0, 20);
  const hasMore = lines.length > 20;

  return (
    <div className="border border-gray-100 rounded-lg overflow-hidden">
      <div className="p-4 bg-gray-50 max-h-[500px] overflow-y-auto">
        <div className="space-y-3">
          {displayLines.map((line, index) => {
            // Try to parse speaker from line (format: "Speaker: text" or "[Speaker] text")
            const speakerMatch = line.match(/^(?:\[([^\]]+)\]|([^:]+):)\s*(.+)$/);

            if (speakerMatch) {
              const speaker = speakerMatch[1] || speakerMatch[2];
              const text = speakerMatch[3];
              return (
                <div key={index} className="text-sm">
                  <span className="font-medium text-accent">{speaker}:</span>
                  <span className="text-gray-700 ml-2">{text}</span>
                </div>
              );
            }

            return (
              <div key={index} className="text-sm text-gray-700">
                {line}
              </div>
            );
          })}
        </div>
      </div>

      {hasMore && (
        <button
          onClick={() => setExpanded(!expanded)}
          className="w-full py-2 px-4 text-sm text-gray-500 hover:text-gray-700 hover:bg-gray-50 border-t border-gray-100 transition-colors"
        >
          {expanded ? 'Show less' : `Show ${lines.length - 20} more lines`}
        </button>
      )}
    </div>
  );
}
