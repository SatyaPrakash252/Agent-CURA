import React from 'react';
import AuthWrapper from '@/components/layout/AuthWrapper';
import Header from '@/components/layout/Header';
import Sidebar from '@/components/layout/Sidebar';

export default function AppLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <AuthWrapper>
      <div className="flex min-h-screen">
        <Sidebar />
        <div className="flex-1 lg:ml-56 flex flex-col min-h-screen">
          <Header />
          <main id="main-content" className="flex-1 pt-14 px-6 lg:px-10 pb-12">
            <div className="max-w-container mx-auto pt-6">{children}</div>
          </main>
        </div>
      </div>
    </AuthWrapper>
  );
}
