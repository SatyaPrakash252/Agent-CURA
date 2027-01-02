'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import Button from '@/components/ui/Button';
import Dialog from '@/components/ui/Dialog';
import Field from '@/components/ui/Field';
import StatusChip from '@/components/ui/StatusChip';
import TextField from '@/components/ui/TextField';
import Wordmark from '@/components/ui/Wordmark';
import { WarningIcon } from '@/components/icons';
import { useAuth } from '@/hooks/useAuth';

const SPECIALTIES = [
  'General Medicine',
  'Cardiology',
  'Pediatrics',
  'Internal Medicine',
  'Family Medicine',
  'Neurology',
  'Orthopedics',
  'Dermatology',
  'Emergency Medicine',
  'Other Specialty',
] as const;

export default function LoginPage() {
  const pathname = usePathname();
  const router = useRouter();
  const {
    login,
    signup,
    changePassword,
    mustChangePassword,
    isAuthenticated,
    logout,
  } = useAuth();

  const [mode, setMode] = useState<'login' | 'signup'>('login');
  const [helpOpen, setHelpOpen] = useState(false);

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  const [fullName, setFullName] = useState('');
  const [expertise, setExpertise] = useState<string>(SPECIALTIES[0]);
  const [credentials, setCredentials] = useState('');
  const [inviteCode, setInviteCode] = useState('');

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');

  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [loading, setLoading] = useState(false);

  // Redirect directly visited /login requests into /dashboard once authenticated
  useEffect(() => {
    if (pathname === '/login' && isAuthenticated && !mustChangePassword) {
      router.replace('/dashboard');
    }
  }, [pathname, isAuthenticated, mustChangePassword, router]);

  const handlePasswordChangeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess('');
    if (!currentPassword || !newPassword) {
      setError('Enter both your current password and a new password.');
      return;
    }
    setLoading(true);
    const err = await changePassword(currentPassword, newPassword);
    if (err) {
      setError(err);
    } else {
      setSuccess('Password updated.');
    }
    setLoading(false);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    if (mode === 'login') {
      if (!username.trim() || !password.trim()) {
        setError('Enter both username and password.');
        return;
      }
      setLoading(true);
      const err = await login(username, password);
      if (err) setError(err);
      setLoading(false);
      return;
    }

    if (!fullName.trim() || !username.trim() || !password.trim() || !credentials.trim()) {
      setError('Complete full name, username, password, and credential identifier.');
      return;
    }
    setLoading(true);
    const err = await signup(
      username,
      password,
      fullName,
      expertise,
      credentials,
      inviteCode
    );
    if (err) {
      setError(err);
    } else {
      setSuccess('Clinician account registered. Sign in with your credentials.');
      setMode('login');
    }
    setLoading(false);
  };

  return (
    <div className="min-h-screen flex flex-col bg-paper text-ink">
      <a href="#main-content" className="skip-link">
        Skip to sign in form
      </a>

      <header className="sticky top-0 z-30 h-rail border-b border-ink bg-paper">
        <div className="max-w-container mx-auto h-full px-page flex items-center justify-between gap-4">
          <Link href="/" aria-label="CURA home" className="inline-flex min-h-[44px] items-center">
            <Wordmark className="text-h3" />
          </Link>
          <div className="flex items-center gap-3">
            <Link
              href="/"
              className="inline-flex min-h-[44px] items-center font-sans text-meta text-ink-70 hover:text-ink"
            >
              Overview
            </Link>
            <Button
              variant="ghost"
              size="sm"
              aria-haspopup="dialog"
              aria-expanded={helpOpen}
              onClick={() => setHelpOpen(true)}
            >
              Help
            </Button>
          </div>
        </div>
      </header>

      <main
        id="main-content"
        className="flex-1 max-w-container mx-auto w-full px-page py-12 flex items-start justify-center"
      >
        <div className="w-full max-w-[480px] space-y-6">
          <div className="space-y-2 border-b border-ink pb-4">
            <div className="flex items-center justify-between gap-3">
              <h1 className="text-h1 text-ink">
                {mustChangePassword
                  ? 'Update initial password'
                  : mode === 'login'
                  ? 'Clinical sign in'
                  : 'Register clinician profile'}
              </h1>
              <StatusChip
                variant={mustChangePassword ? 'review' : 'neutral'}
                label={mustChangePassword ? 'Requires review' : 'JWT + refresh'}
              />
            </div>
            <p className="font-serif text-body text-ink-70">
              {mustChangePassword
                ? 'Replace the provisioned credential before opening patient consultations.'
                : 'Authenticate to access consultation transcripts, patient directories, and FHIR export records.'}
            </p>
          </div>

          {mustChangePassword ? (
            <form
              onSubmit={handlePasswordChangeSubmit}
              className="border border-ink bg-surface p-6 space-y-4"
            >
              <Field label="Current password" required>
                <TextField
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  autoComplete="current-password"
                  placeholder="Enter current password"
                />
              </Field>

              <Field label="New password" hint="Maximum 72 bytes for bcrypt verification." required>
                <TextField
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  autoComplete="new-password"
                  placeholder="Enter new password"
                />
              </Field>

              {error ? (
                <div
                  role="alert"
                  className="flex items-start gap-2 border border-accent bg-paper p-3 font-sans text-meta text-accent"
                >
                  <WarningIcon size={16} className="shrink-0 mt-px" />
                  <span>{error}</span>
                </div>
              ) : null}

              {success ? (
                <p role="status" className="border border-ink bg-paper p-3 font-mono text-meta text-ink">
                  {success}
                </p>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                <Button type="submit" variant="primary" disabled={loading}>
                  {loading ? 'Updating…' : 'Update password'}
                </Button>
                <Button type="button" variant="ghost" onClick={() => void logout()}>
                  Sign out
                </Button>
              </div>
            </form>
          ) : (
            <form onSubmit={handleSubmit} className="border border-ink bg-surface p-6 space-y-4">
              {mode === 'signup' && (
                <>
                  <Field label="Full name" required>
                    <TextField
                      type="text"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      autoComplete="name"
                      placeholder="Dr. Arjun Mehta, MD"
                    />
                  </Field>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <Field label="Specialty">
                      <select
                        value={expertise}
                        onChange={(e) => setExpertise(e.target.value)}
                        className="w-full min-h-[44px] rounded-control border border-rule bg-surface px-3 py-2 font-sans text-body text-ink focus:border-ink"
                      >
                        {SPECIALTIES.map((spec) => (
                          <option key={spec} value={spec}>
                            {spec}
                          </option>
                        ))}
                      </select>
                    </Field>

                    <Field label="Credential ID" required>
                      <TextField
                        type="text"
                        mono
                        value={credentials}
                        onChange={(e) => setCredentials(e.target.value)}
                        placeholder="REG-2041"
                      />
                    </Field>
                  </div>

                  <Field
                    label="Invitation code"
                    hint="Required when the backend runs with APP_ENV=production."
                  >
                    <TextField
                      type="text"
                      mono
                      value={inviteCode}
                      onChange={(e) => setInviteCode(e.target.value)}
                      placeholder="Provided by administrator"
                    />
                  </Field>
                </>
              )}

              <Field label="Username" required>
                <TextField
                  type="text"
                  mono
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  autoComplete="username"
                  placeholder="clinician_username"
                />
              </Field>

              <Field label="Password" required>
                <TextField
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  placeholder="Enter password"
                />
              </Field>

              {error ? (
                <div
                  role="alert"
                  className="flex items-start gap-2 border border-accent bg-paper p-3 font-sans text-meta text-accent"
                >
                  <WarningIcon size={16} className="shrink-0 mt-px" />
                  <span>{error}</span>
                </div>
              ) : null}

              {success ? (
                <p role="status" className="border border-ink bg-paper p-3 font-mono text-meta text-ink">
                  {success}
                </p>
              ) : null}

              <div className="pt-2 space-y-3">
                <Button type="submit" variant="primary" className="w-full" disabled={loading}>
                  {loading
                    ? 'Verifying…'
                    : mode === 'login'
                    ? 'Sign in'
                    : 'Register clinician profile'}
                </Button>

                <button
                  type="button"
                  onClick={() => {
                    setMode(mode === 'login' ? 'signup' : 'login');
                    setError('');
                    setSuccess('');
                  }}
                  className="inline-flex min-h-[44px] w-full items-center justify-center font-sans text-meta text-ink-70 hover:text-ink underline underline-offset-4"
                >
                  {mode === 'login'
                    ? 'Register a new clinician profile'
                    : 'Use an existing account to sign in'}
                </button>
              </div>
            </form>
          )}
        </div>
      </main>

      <Dialog
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
        title="Sign-in and authentication notes"
        size="sm"
        footer={
          <Button variant="primary" onClick={() => setHelpOpen(false)}>
            Close
          </Button>
        }
      >
        <div className="space-y-3 font-sans text-body text-ink-70">
          <p>
            Password managers and clipboard paste are supported on all password inputs. Accounts lock temporarily for 15 minutes after 5 consecutive failed logins.
          </p>
          <p>
            If the backend service has been idle for 15 minutes on the free Render tier, the first login request may take 30 to 60 seconds while the container wakes.
          </p>
        </div>
      </Dialog>
    </div>
  );
}
