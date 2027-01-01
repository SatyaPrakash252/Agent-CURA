import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { EvidenceSection } from '@/components/marketing/EvidenceSection';
import { HeroSection } from '@/components/marketing/HeroSection';
import { LimitsBand } from '@/components/marketing/LimitsBand';
import { MarketingFooter } from '@/components/marketing/MarketingFooter';
import { MarketingHeader } from '@/components/marketing/MarketingHeader';
import { PipelineSection } from '@/components/marketing/PipelineSection';
import { RibbonBand } from '@/components/marketing/RibbonBand';

interface RibbonDataset {
  meta: {
    duration_seconds: number;
    word_count: number;
    p50_ms: number;
    p95_ms: number;
  };
  note: {
    S: string;
    O: string;
    A: string;
    P: string;
    icd: Array<{ code: string; description: string }>;
  };
  fhir_excerpt: Record<string, unknown>;
}

function loadRibbonData(): RibbonDataset {
  const filePath = path.join(process.cwd(), 'public', 'data', 'ribbon.json');
  const raw = fs.readFileSync(filePath, 'utf8');
  return JSON.parse(raw) as RibbonDataset;
}

export default function MarketingHomePage() {
  const data = loadRibbonData();
  const primaryIcd = data.note.icd[0] || {
    code: 'J02.9',
    description: 'Acute pharyngitis, unspecified',
  };
  const p50Sec = (data.meta.p50_ms / 1000).toFixed(1);
  const p95Sec = (data.meta.p95_ms / 1000).toFixed(2);
  const fhirJson = JSON.stringify(data.fhir_excerpt, null, 2);

  return (
    <div className="min-h-screen flex flex-col bg-paper text-ink">
      <MarketingHeader />
      <main id="main-content" className="flex-1">
        <HeroSection
          wordCount={data.meta.word_count}
          p50Seconds={p50Sec}
          p95Seconds={p95Sec}
          icdCode={primaryIcd.code}
          icdDescription={primaryIcd.description}
        />
        <RibbonBand
          wordCount={data.meta.word_count}
          durationSeconds={data.meta.duration_seconds}
          note={data.note}
        />
        <PipelineSection />
        <EvidenceSection fhirJson={fhirJson} />
        <LimitsBand />
      </main>
      <MarketingFooter />
    </div>
  );
}
