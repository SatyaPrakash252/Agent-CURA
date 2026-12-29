'use client';

import React, { useState } from 'react';
import { useAuth } from '../../hooks/useAuth';
import MedicalAgentLogo from '../../components/ui/MedicalAgentLogo';

export default function LoginPage() {
  const { login, signup, changePassword, mustChangePassword, logout } = useAuth();
  const [mode, setMode] = useState<'login' | 'signup'>('login');

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  const [fullName, setFullName] = useState('');
  const [expertise, setExpertise] = useState('General Medicine');
  const [credentials, setCredentials] = useState('');
  const [inviteCode, setInviteCode] = useState('');

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');

  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [loading, setLoading] = useState(false);

  const handlePasswordChangeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess('');
    if (!currentPassword || !newPassword) {
      setError('Please enter your current and new passwords');
      return;
    }
    setLoading(true);
    const err = await changePassword(currentPassword, newPassword);
    if (err) {
      setError(err);
    } else {
      setSuccess('Password updated successfully!');
    }
    setLoading(false);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccess('');

    if (mode === 'login') {
      if (!username.trim() || !password.trim()) {
        setError('Please enter both username and password');
        return;
      }
      setLoading(true);
      const err = await login(username, password);
      if (err) {
        setError(err);
      }
      setLoading(false);
    } else {
      if (!fullName.trim() || !username.trim() || !password.trim() || !credentials.trim()) {
        setError('Please fill in all details including license credentials');
        return;
      }
      setLoading(true);
      const err = await signup(username, password, fullName, expertise, credentials, inviteCode);
      if (err) {
        setError(err);
      } else {
        setSuccess('Doctor profile registered and verified successfully!');
        setTimeout(() => {
          setMode('login');
          setSuccess('');
        }, 1500);
      }
      setLoading(false);
    }
  };

  const specialties = [
    'General Medicine',
    'Cardiology',
    'Pediatrics',
    'Internal Medicine',
    'Family Medicine',
    'Neurology',
    'Orthopedics',
    'Dermatology',
    'Emergency Medicine',
    'Other Specialty'
  ];

  if (mustChangePassword) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#09090b] px-4 py-12">
        <div className="w-full max-w-md">
          <div className="text-center mb-8 animate-in">
            <MedicalAgentLogo className="w-16 h-16 mx-auto mb-4" />
            <h1 className="text-2xl font-bold text-white tracking-tight">Password Update Required</h1>
            <p className="text-[13px] text-[#52525b] mt-1.5">Replace your initial password before accessing clinical data.</p>
          </div>
          <form onSubmit={handlePasswordChangeSubmit} className="space-y-4">
            <div className="surface p-8 space-y-5 rounded-2xl border border-[#27272a]/40 bg-[#09090b]/50 backdrop-blur-md">
              <div>
                <label className="label mb-1.5 block">Current Password</label>
                <input
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="••••••••"
                  autoComplete="current-password"
                  className="input w-full"
                  required
                />
              </div>
              <div>
                <label className="label mb-1.5 block">New Password (max 72 bytes)</label>
                <input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="••••••••"
                  autoComplete="new-password"
                  className="input w-full"
                  required
                />
              </div>
              {error && (
                <div className="px-3.5 py-2.5 rounded-xl bg-red-500/10 border border-red-500/20">
                  <p className="text-[12px] text-red-400">{error}</p>
                </div>
              )}
              {success && (
                <div className="px-3.5 py-2.5 rounded-xl bg-[#10b981]/10 border border-[#10b981]/20">
                  <p className="text-[12px] text-[#10b981]">{success}</p>
                </div>
              )}
              <button
                type="submit"
                disabled={loading}
                className="w-full py-2.5 rounded-xl bg-gradient-to-r from-[#6366f1] to-[#8b5cf6] text-white text-[13px] font-medium disabled:opacity-50"
              >
                {loading ? 'Updating Password…' : 'Update Password'}
              </button>
              <button
                type="button"
                onClick={() => logout()}
                className="w-full text-[12px] text-[#71717a] hover:text-white"
              >
                Sign out
              </button>
            </div>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-[#09090b] px-4 py-12">
      <div className="w-full max-w-md">
        <div className="text-center mb-8 animate-in">
          <MedicalAgentLogo className="w-16 h-16 mx-auto mb-4" />
          <h1 className="text-2xl font-bold text-white tracking-tight">Project Cura</h1>
          <p className="text-[13px] text-[#52525b] mt-1.5">Agentic Clinical Documentation OS</p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="surface p-8 space-y-5 rounded-2xl border border-[#27272a]/40 bg-[#09090b]/50 backdrop-blur-md">
            <div className="flex items-center justify-between border-b border-[#27272a]/60 pb-3 mb-2">
              <h2 className="text-[15px] font-semibold text-white">
                {mode === 'login' ? 'Doctor Sign In' : 'Register New Doctor'}
              </h2>
              <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[10px] font-medium bg-[#10b981]/10 text-[#10b981] border border-[#10b981]/20">
                <span className="w-1.5 h-1.5 rounded-full bg-[#10b981] animate-pulse" />
                Secure Portal
              </span>
            </div>

            {mode === 'signup' && (
              <>
                <div>
                  <label className="label mb-1.5 block">Full Name</label>
                  <input
                    type="text"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="e.g. Dr. Sarah Jenkins, MD"
                    className="input w-full"
                    required
                  />
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="label mb-1.5 block">Medical Specialty</label>
                    <select
                      value={expertise}
                      onChange={(e) => setExpertise(e.target.value)}
                      className="input w-full bg-[#09090b] text-white border-[#27272a] focus:border-[#6366f1]"
                    >
                      {specialties.map((spec) => (
                        <option key={spec} value={spec} className="bg-[#09090b]">
                          {spec}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="label mb-1.5 block">License / NPI Number</label>
                    <input
                      type="text"
                      value={credentials}
                      onChange={(e) => setCredentials(e.target.value)}
                      placeholder="e.g. NPI-8749204"
                      className="input w-full"
                      required
                    />
                  </div>
                </div>

                <div>
                  <label className="label mb-1.5 block">Invitation Code</label>
                  <input
                    type="text"
                    value={inviteCode}
                    onChange={(e) => setInviteCode(e.target.value)}
                    placeholder="Required in production"
                    className="input w-full"
                  />
                </div>
              </>
            )}

            <div>
              <label className="label mb-1.5 block">Username</label>
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="doctor_username"
                autoComplete="username"
                className="input w-full"
                required
              />
            </div>

            <div>
              <label className="label mb-1.5 block">Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                className="input w-full"
                required
              />
            </div>

            {error && (
              <div className="px-3.5 py-2.5 rounded-xl bg-red-500/10 border border-red-500/20">
                <p className="text-[12px] text-red-400">{error}</p>
              </div>
            )}

            {success && (
              <div className="px-3.5 py-2.5 rounded-xl bg-[#10b981]/10 border border-[#10b981]/20">
                <p className="text-[12px] text-[#10b981]">{success}</p>
              </div>
            )}

            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 rounded-xl bg-gradient-to-r from-[#6366f1] to-[#8b5cf6] hover:from-[#5558e6] hover:to-[#7c4ee6] text-white text-[13px] font-medium transition-all duration-150 shadow-lg shadow-[#6366f1]/25 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {loading ? (
                <span className="flex items-center justify-center gap-2">
                  <span className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                  Verifying Credentials…
                </span>
              ) : (
                mode === 'login' ? 'Sign in' : 'Verify & Register Doctor Profile'
              )}
            </button>
          </div>

          <div className="flex flex-col items-center space-y-3 mt-4 text-[12px]">
            <button
              type="button"
              onClick={() => {
                setMode(mode === 'login' ? 'signup' : 'login');
                setError('');
                setSuccess('');
              }}
              className="text-[#6366f1] hover:text-[#8b5cf6] font-medium transition-colors duration-150"
            >
              {mode === 'login'
                ? 'Are you a new doctor? Create your credentialed profile'
                : 'Already have a verified account? Sign In'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
