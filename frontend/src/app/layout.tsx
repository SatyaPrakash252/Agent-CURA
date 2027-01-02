import React from 'react';
import type { Metadata, Viewport } from 'next';
import { IBM_Plex_Mono, Instrument_Sans, Source_Serif_4 } from 'next/font/google';
import ViewTransitionController from '@/components/layout/ViewTransitionController';
import './globals.css';

const instrumentSans = Instrument_Sans({
  subsets: ['latin'],
  weight: ['400', '500'],
  display: 'swap',
  preload: true,
  adjustFontFallback: true,
  variable: '--font-sans',
});

const sourceSerif4 = Source_Serif_4({
  subsets: ['latin'],
  display: 'swap',
  preload: true,
  adjustFontFallback: true,
  variable: '--font-serif',
});

const ibmPlexMono = IBM_Plex_Mono({
  subsets: ['latin'],
  weight: ['400', '500'],
  display: 'swap',
  preload: false,
  adjustFontFallback: true,
  variable: '--font-mono',
});

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
};

export const metadata: Metadata = {
  title: 'CURA — Clinical Documentation System',
  description:
    'Consultation audio becomes a structured SOAP note, ICD-10-CM candidates and an HL7 FHIR R4 bundle.',
  authors: [{ name: 'Project CURA' }],
  manifest: '/manifest.json',
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="en"
      className={`${instrumentSans.variable} ${sourceSerif4.variable} ${ibmPlexMono.variable}`}
    >
      <body className="bg-paper text-ink antialiased overflow-x-hidden">
        <a href="#main-content" className="skip-link">
          Skip to content
        </a>
        <ViewTransitionController />
        {children}
      </body>
    </html>
  );
}
