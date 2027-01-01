import React from 'react';
import { AuthProvider } from '@/hooks/useAuth';

export default function LoginLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return <AuthProvider>{children}</AuthProvider>;
}
