'use client';

import React from 'react';
import { AuthProvider, useAuth } from '@/hooks/useAuth';
import LoginPage from '@/app/login/page';

interface AuthWrapperProps {
  children: React.ReactNode;
}

function AuthContent({ children }: AuthWrapperProps) {
  const { isAuthenticated, mustChangePassword, loading } = useAuth();

  if (loading) {
    return (
      <main
        id="main-content"
        className="min-h-screen flex items-center justify-center bg-paper text-ink px-page"
      >
        <p role="status" aria-live="polite" className="font-mono text-meta text-ink-55">
          Checking session…
        </p>
      </main>
    );
  }

  if (!isAuthenticated || mustChangePassword) {
    return <LoginPage />;
  }

  return <>{children}</>;
}

export default function AuthWrapper({ children }: AuthWrapperProps) {
  return (
    <AuthProvider>
      <AuthContent>{children}</AuthContent>
    </AuthProvider>
  );
}
