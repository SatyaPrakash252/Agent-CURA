import React from 'react';
import AppRail from '@/components/layout/AppRail';
import AuthWrapper from '@/components/layout/AuthWrapper';

export default function AppLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <AuthWrapper>
      <div className="min-h-screen flex flex-col bg-paper text-ink">
        <a href="#main-content" className="skip-link">
          Skip to main content
        </a>
        <AppRail />
        <main id="main-content" className="flex-1 w-full">
          <div className="max-w-container mx-auto px-page py-8">{children}</div>
        </main>
      </div>
    </AuthWrapper>
  );
}
