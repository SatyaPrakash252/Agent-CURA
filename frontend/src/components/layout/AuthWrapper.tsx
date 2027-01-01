'use client';

import React from 'react';
import { AuthProvider, useAuth } from '../../hooks/useAuth'; // updated path resolution
import LoginPage from '../../app/login/page';

interface AuthWrapperProps {
  children: React.ReactNode;
}

function AuthContent({ children }: AuthWrapperProps) {
  const { isAuthenticated, loading } = useAuth();

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-paper text-ink">
        <p role="status" aria-live="polite" className="font-mono text-meta text-ink-55">
          Checking session…
        </p>
      </div>
    );
  }

  if (!isAuthenticated) {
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

