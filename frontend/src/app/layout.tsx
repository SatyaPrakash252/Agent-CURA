import type { Metadata, Viewport } from 'next';
import { IBM_Plex_Mono, Instrument_Sans, Source_Serif_4 } from 'next/font/google';
import './globals.css';
import Sidebar from '@/components/layout/Sidebar';
import Header from '@/components/layout/Header';
import AuthWrapper from '@/components/layout/AuthWrapper';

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
    'Clinical documentation prototype capturing consultation audio and structuring SOAP notes, ICD-10-CM candidates, and FHIR R4 bundles.',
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
        <AuthWrapper>
          <div className="flex min-h-screen">
            <Sidebar />
            <div className="flex-1 flex flex-col min-h-screen">
              <Header />
              <main id="main-content" className="flex-1 px-6 pb-12">
                <div className="max-w-container mx-auto pt-6">{children}</div>
              </main>
            </div>
          </div>
        </AuthWrapper>
      </body>
    </html>
  );
}
