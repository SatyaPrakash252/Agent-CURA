/* ===========================================
   Project Cura – In-Memory Access Token & Refresh Helper
   =========================================== */

import { API_V1 } from "./constants";

const REFRESH_STORAGE_KEY = "cura_refresh_token";
const LEGACY_ACCESS_STORAGE_KEY = "cura_token";

// Access token stays strictly in memory (never localStorage).
let memoryAccessToken: string | null = null;
let inflightRefresh: Promise<string | null> | null = null;
let onAuthFailureHandler: (() => void) | null = null;

export function setOnAuthFailure(handler: (() => void) | null): void {
  onAuthFailureHandler = handler;
}

export function getAccessToken(): string | null {
  return memoryAccessToken;
}

export function getRefreshToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(REFRESH_STORAGE_KEY);
}

export function setSessionTokens(accessToken: string, refreshToken?: string | null): void {
  memoryAccessToken = accessToken;
  if (typeof window !== "undefined") {
    localStorage.removeItem(LEGACY_ACCESS_STORAGE_KEY);
    if (refreshToken) {
      // Known limitation: refresh token is stored in localStorage because
      // httpOnly cookies require a same-site backend, which the split
      // Vercel (frontend) / Render (backend) free-tier hosting prevents.
      localStorage.setItem(REFRESH_STORAGE_KEY, refreshToken);
    }
  }
}

export function clearSessionTokens(): void {
  memoryAccessToken = null;
  if (typeof window !== "undefined") {
    localStorage.removeItem(REFRESH_STORAGE_KEY);
    localStorage.removeItem(LEGACY_ACCESS_STORAGE_KEY);
  }
}

export async function refreshAccessToken(): Promise<string | null> {
  if (inflightRefresh) {
    return inflightRefresh;
  }

  const refreshToken = getRefreshToken();
  if (!refreshToken) {
    return null;
  }

  inflightRefresh = (async () => {
    try {
      const res = await fetch(`${API_V1}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!res.ok) {
        clearSessionTokens();
        onAuthFailureHandler?.();
        return null;
      }
      const data = await res.json();
      if (!data.access_token) {
        clearSessionTokens();
        onAuthFailureHandler?.();
        return null;
      }
      setSessionTokens(data.access_token, data.refresh_token || refreshToken);
      return data.access_token as string;
    } catch {
      return null;
    } finally {
      inflightRefresh = null;
    }
  })();

  return inflightRefresh;
}

export async function authFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const buildHeaders = (token: string | null) => {
    const headers = new Headers(init.headers);
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    return headers;
  };

  let res = await fetch(input, { ...init, headers: buildHeaders(memoryAccessToken) });
  if (res.status === 401 && getRefreshToken()) {
    const newAccessToken = await refreshAccessToken();
    if (newAccessToken) {
      res = await fetch(input, { ...init, headers: buildHeaders(newAccessToken) });
    }
  }
  return res;
}
