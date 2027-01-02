import React from 'react';
import Link from 'next/link';
import { ArrowIcon } from '@/components/icons/ArrowIcon.svg';
import Rule from '@/components/ui/Rule';
import StatusChip from '@/components/ui/StatusChip';

export interface HeroExcerptProps {
  wordCount: number;
  p50Seconds: string;
  p95Seconds: string;
  icdCode: string;
  icdDescription: string;
}

const PREVIEW_TURNS = [
  {
    speaker: 'Doctor',
    time: '00:00',
    datetime: 'PT0S',
    text: 'Good morning. What brings you into the clinic today?',
  },
  {
    speaker: 'Patient',
    time: '00:04',
    datetime: 'PT4S',
    text: 'I have had a sore throat for three days, and it hurts when I swallow.',
  },
  {
    speaker: 'Patient',
    time: '00:13',
    datetime: 'PT13S',
    text: 'Mild fever around 100.4°F last night, with no cough and no rash.',
  },
];

export function HeroSection({
  wordCount,
  p50Seconds,
  p95Seconds,
  icdCode,
  icdDescription,
}: HeroExcerptProps) {
  return (
    <section
      aria-labelledby="hero-heading"
      className="px-page py-12 md:py-16"
    >
      <div className="max-w-container mx-auto grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left 7 columns */}
        <div className="lg:col-span-7 space-y-6">
          <h1 id="hero-heading" className="text-display text-ink">
            A consultation becomes a SOAP note, three ICD-10 codes and a FHIR bundle in {p50Seconds} seconds.
          </h1>

          <p className="font-serif text-body-lg text-ink-70 max-w-prose">
            Audio streams from the browser to Deepgram Nova-2 over a WebSocket. Three Groq-hosted language models then draft structured clinical sections while deterministic rules check drug interactions and dosage bounds.
          </p>

          <div className="flex flex-wrap items-center gap-6 pt-2">
            <Link
              href="/consultation"
              className="inline-flex min-h-[44px] items-center justify-center rounded-none bg-ink px-6 py-3 font-sans text-body font-medium text-paper border border-ink hover:bg-ink-70 hover:border-ink-70 active:translate-y-px active:border-ink transition-[transform,background-color,border-color] duration-state ease-ui"
            >
              Open the workspace
            </Link>

            <a
              href="#pipeline"
              className="inline-flex min-h-[44px] items-center gap-2 font-sans text-body font-medium text-ink underline underline-offset-4 hover:text-ink-70 transition-colors duration-state ease-ui"
            >
              <span>Read the pipeline</span>
              <ArrowIcon size={20} direction="right" />
            </a>
          </div>
        </div>

        {/* Right 5 columns: real DOM clinical record excerpt */}
        <aside
          aria-label="Live consultation record preview"
          className="lg:col-span-5 bg-surface border border-ink"
        >
          <div className="px-4 py-3 border-b border-ink flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono text-meta text-ink-70">
              Synthetic transcript · {wordCount} words
            </span>
            <span className="font-mono text-micro text-ink tabular-nums">
              Finalised in {p50Seconds}s (p95 {p95Seconds}s)
            </span>
          </div>

          <ol className="divide-y divide-rule">
            {PREVIEW_TURNS.map((turn, idx) => (
              <li
                key={idx}
                data-highlighted={turn.speaker === 'Doctor' ? 'true' : 'false'}
                className="cura-transcript-turn px-4 py-3 space-y-1 transition-colors duration-state ease-ui hover:bg-paper"
              >
                <div className="flex items-center justify-between gap-2">
                  <strong className="font-sans text-meta font-medium text-ink">
                    {turn.speaker}
                  </strong>
                  <time
                    dateTime={turn.datetime}
                    className="font-mono text-micro text-ink-55 tabular-nums"
                  >
                    {turn.time}
                  </time>
                </div>
                <p className="font-sans text-meta text-ink-70">{turn.text}</p>
              </li>
            ))}
          </ol>

          <Rule emphasis="strong" />

          <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-3 bg-paper">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <StatusChip variant="neutral" label={icdCode} />
                <span className="font-sans text-meta text-ink">
                  {icdDescription}
                </span>
              </div>
              <p className="font-mono text-micro text-ink-55">
                HL7 FHIR R4 Bundle · Encounter + Condition + MedicationRequest
              </p>
            </div>
            <StatusChip variant="ok" label="Verified local lookup" />
          </div>
        </aside>
      </div>
    </section>
  );
}
