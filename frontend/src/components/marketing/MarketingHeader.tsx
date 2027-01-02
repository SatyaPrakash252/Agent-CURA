import React from 'react';
import Link from 'next/link';
import Wordmark from '@/components/ui/Wordmark';

export function MarketingHeader() {
  return (
    <header className="sticky top-0 z-30 h-rail bg-paper border-b border-ink">
      <div className="max-w-container mx-auto h-full px-page flex items-center justify-between gap-4">
        <Link
          href="/"
          aria-label="CURA home"
          className="inline-flex min-h-[44px] items-center"
        >
          <Wordmark className="text-h3" />
        </Link>

        <nav aria-label="Primary" className="flex items-center gap-6">
          <a
            href="#pipeline"
            className="cura-nav-link hidden sm:inline-flex min-h-[44px] items-center font-sans text-meta text-ink-70 hover:text-ink transition-colors duration-state ease-ui"
          >
            Pipeline
          </a>
          <Link
            href="/consultation"
            className="cura-nav-link inline-flex min-h-[44px] items-center font-sans text-meta font-medium text-ink transition-colors duration-state ease-ui"
          >
            Workspace
          </Link>
          <Link
            href="/login"
            className="inline-flex min-h-[44px] items-center border border-ink bg-surface px-3 py-1 font-sans text-meta font-medium text-ink hover:bg-ink hover:text-paper active:translate-y-px active:border-ink transition-[transform,background-color,border-color,color] duration-state ease-ui"
          >
            Sign in
          </Link>
        </nav>
      </div>
    </header>
  );
}
