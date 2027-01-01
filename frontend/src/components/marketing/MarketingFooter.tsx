import React from 'react';
import Wordmark from '@/components/ui/Wordmark';

export function MarketingFooter() {
  const commitSha = process.env.NEXT_PUBLIC_COMMIT_SHA || 'master';
  const buildDate = process.env.NEXT_PUBLIC_BUILD_DATE || '2027-01-02';

  return (
    <footer className="bg-paper text-ink px-page py-12">
      <div className="max-w-container mx-auto flex flex-col md:flex-row md:items-center justify-between gap-6">
        <div className="space-y-2">
          <Wordmark className="text-h3" />
          <p className="font-mono text-meta text-ink-55 tabular-nums">
            Commit {commitSha} · Built {buildDate} · Synthetic demo only
          </p>
        </div>

        <nav aria-label="Footer links" className="flex flex-wrap items-center gap-6">
          <a
            href="https://github.com/SatyaPrakash252/Agent-CURA"
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-[44px] items-center font-sans text-meta text-ink hover:underline underline-offset-4"
          >
            GitHub
          </a>
          <a
            href="https://github.com/SatyaPrakash252/Agent-CURA/blob/master/docs/ARCHITECTURE.md"
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-[44px] items-center font-sans text-meta text-ink hover:underline underline-offset-4"
          >
            API &amp; Architecture docs
          </a>
          <a
            href="https://github.com/SatyaPrakash252/Agent-CURA/blob/master/frontend/LICENSES.md"
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-[44px] items-center font-sans text-meta text-ink hover:underline underline-offset-4"
          >
            Licence note
          </a>
        </nav>
      </div>
    </footer>
  );
}
