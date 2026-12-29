'use client';

import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { API_V1 } from '../lib/constants';
import {
  clearSessionTokens,
  getAccessToken,
  getRefreshToken,
  refreshAccessToken,
  setOnAuthFailure,
  setSessionTokens,
} from '../lib/authClient';

interface User {
  username: string;
  full_name: string;
  role: string;
  org_id?: string;
  must_change_password?: boolean;
  expertise?: string;
  credentials?: string;
}

interface AuthState {
  user: User | null;
  token: string | null;
  loading: boolean;
}

interface AuthContextType {
  user: User | null;
  token: string | null;
  loading: boolean;
  isAuthenticated: boolean;
  mustChangePassword: boolean;
  login: (username: string, password: string) => Promise<string | null>;
  signup: (
    username: string,
    password: string,
    fullName: string,
    expertise: string,
    credentials: string,
    inviteCode?: string
  ) => Promise<string | null>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<string | null>;
  logout: () => Promise<void>;
  getAuthHeaders: () => Record<string, string>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<AuthState>({
    user: null,
    token: null,
    loading: true,
  });

  const handleForcedLogout = useCallback(() => {
    clearSessionTokens();
    setState({ user: null, token: null, loading: false });
  }, []);

  useEffect(() => {
    setOnAuthFailure(handleForcedLogout);
    return () => setOnAuthFailure(null);
  }, [handleForcedLogout]);

  useEffect(() => {
    let active = true;
    const restoreSession = async () => {
      // Remove any legacy access token previously saved in localStorage
      if (typeof window !== 'undefined') {
        localStorage.removeItem('cura_token');
      }
      const refresh = getRefreshToken();
      if (!refresh) {
        if (active) setState((prev) => ({ ...prev, loading: false }));
        return;
      }
      const accessToken = await refreshAccessToken();
      if (!accessToken) {
        if (active) setState({ user: null, token: null, loading: false });
        return;
      }
      try {
        const res = await fetch(`${API_V1}/auth/me`, {
          headers: { Authorization: `Bearer ${accessToken}` },
        });
        if (res.ok && active) {
          const user = await res.json();
          setState({ user, token: accessToken, loading: false });
          return;
        }
      } catch {}
      clearSessionTokens();
      if (active) setState({ user: null, token: null, loading: false });
    };
    restoreSession();
    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async (username: string, password: string): Promise<string | null> => {
    try {
      const res = await fetch(`${API_V1}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });

      if (res.ok) {
        const data = await res.json();
        setSessionTokens(data.access_token, data.refresh_token);
        setState({
          user: {
            username: data.username,
            full_name: data.full_name,
            role: data.role,
            org_id: data.org_id,
            must_change_password: !!data.must_change_password,
            expertise: data.expertise,
            credentials: data.credentials,
          },
          token: data.access_token,
          loading: false,
        });
        return null;
      } else {
        const err = await res.json().catch(() => ({ detail: 'Login failed' }));
        return err.detail || 'Invalid credentials';
      }
    } catch {
      return 'Network error. Is the backend running?';
    }
  }, []);

  const signup = useCallback(async (
    username: string,
    password: string,
    fullName: string,
    expertise: string,
    credentials: string,
    inviteCode = ''
  ): Promise<string | null> => {
    try {
      const res = await fetch(`${API_V1}/auth/signup`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          username,
          password,
          full_name: fullName,
          expertise,
          credentials,
          invite_code: inviteCode,
        }),
      });

      if (res.ok) {
        const data = await res.json();
        setSessionTokens(data.access_token, data.refresh_token);
        setState({
          user: {
            username: data.username,
            full_name: data.full_name,
            role: data.role,
            org_id: data.org_id,
            must_change_password: !!data.must_change_password,
            expertise: data.expertise,
            credentials: data.credentials,
          },
          token: data.access_token,
          loading: false,
        });
        return null;
      } else {
        const err = await res.json().catch(() => ({ detail: 'Registration failed' }));
        return err.detail || 'Failed to register doctor';
      }
    } catch {
      return 'Network error. Is the backend running?';
    }
  }, []);

  const changePassword = useCallback(async (
    currentPassword: string,
    newPassword: string
  ): Promise<string | null> => {
    try {
      const activeToken = getAccessToken() || state.token;
      const res = await fetch(`${API_V1}/auth/change-password`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(activeToken ? { Authorization: `Bearer ${activeToken}` } : {}),
        },
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });

      if (res.ok) {
        const data = await res.json();
        setSessionTokens(data.access_token, data.refresh_token);
        setState({
          user: {
            username: data.username,
            full_name: data.full_name,
            role: data.role,
            org_id: data.org_id,
            must_change_password: false,
            expertise: data.expertise,
            credentials: data.credentials,
          },
          token: data.access_token,
          loading: false,
        });
        return null;
      } else {
        const err = await res.json().catch(() => ({ detail: 'Password change failed' }));
        return err.detail || 'Failed to change password';
      }
    } catch {
      return 'Network error. Is the backend running?';
    }
  }, [state.token]);

  const logout = useCallback(async () => {
    const refresh = getRefreshToken();
    try {
      await fetch(`${API_V1}/auth/logout`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refresh || '' }),
      });
    } catch {}
    clearSessionTokens();
    setState({ user: null, token: null, loading: false });
  }, []);

  const getAuthHeaders = useCallback((): Record<string, string> => {
    const activeToken = getAccessToken() || state.token;
    if (activeToken) {
      return { Authorization: `Bearer ${activeToken}` };
    }
    return {};
  }, [state.token]);

  return (
    <AuthContext.Provider value={{
      user: state.user,
      token: state.token,
      loading: state.loading,
      isAuthenticated: !!state.user,
      mustChangePassword: !!state.user?.must_change_password,
      login,
      signup,
      changePassword,
      logout,
      getAuthHeaders,
    }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
