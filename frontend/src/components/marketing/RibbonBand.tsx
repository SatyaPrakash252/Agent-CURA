import React from 'react';
import { Ribbon } from '@/components/ribbon/Ribbon';

export interface RibbonBandProps {
  wordCount: number;
  durationSeconds: number;
  note: {
    S: string;
    O: string;
    A: string;
    P: string;
    icd: Array<{ code: string; description: string }>;
  };
}

export function RibbonBand({ wordCount, durationSeconds, note }: RibbonBandProps) {
  const lanes = [
    { key: 'S', label: 'Subjective', text: note.S },
    { key: 'O', label: 'Objective', text: note.O },
    { key: 'A', label: 'Assessment', text: note.A },
    { key: 'P', label: 'Plan', text: note.P.split('\n')[0] || note.P },
  ];

  return (
    <section
      id="ribbon"
      aria-labelledby="heading-ribbon"
      className="scroll-mt-rail w-full min-h-[60vh] lg:min-h-screen border-t border-b border-ink bg-surface px-page py-12 flex flex-col justify-between gap-6"
    >
      <div className="max-w-container mx-auto w-full flex flex-col md:flex-row md:items-end justify-between gap-4">
        <div className="space-y-2 max-w-prose">
          <h2 id="heading-ribbon" className="text-h1 text-ink">
            Unstructured speech turns into four clinical sections
          </h2>
          <p className="font-serif text-body-lg text-ink-70">
            Every segment along the consultation timeline corresponds to spoken word durations before downstream agents classify symptoms, vitals, diagnosis and follow-up instructions.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <span className="font-mono text-meta text-ink-70 tabular-nums">
            {wordCount} words · {durationSeconds}s
          </span>
        </div>
      </div>

      <div className="max-w-container mx-auto w-full">
        <Ribbon
          wordCount={wordCount}
          durationSeconds={durationSeconds}
          icdCodes={note.icd}
        />
      </div>

      <div
        id="ribbon-structured"
        className="max-w-container mx-auto w-full grid grid-cols-1 md:grid-cols-4 border-t border-l border-ink bg-paper"
      >
        {lanes.map((lane) => (
          <div key={lane.key} className="border-r border-b border-ink p-4 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-meta font-medium text-ink">
                {lane.key} · {lane.label}
              </span>
            </div>
            <p className="font-sans text-meta text-ink-70">{lane.text}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
