/* ===========================================
   CURA - Constants & Endpoint Configuration
   =========================================== */

const getApiBaseUrl = () => {
  const envUrl = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (envUrl && envUrl.length > 0 && envUrl !== "http://localhost:8000") {
    return envUrl.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }
  return envUrl || "http://127.0.0.1:8000";
};

const getWsBaseUrl = () => {
  const envUrl = process.env.NEXT_PUBLIC_API_BASE_URL;
  let wsUrl = "ws://127.0.0.1:8000";

  if (envUrl && envUrl.length > 0 && envUrl !== "http://localhost:8000") {
    wsUrl = envUrl.replace(/\/+$/, "").replace(/^https/, "wss").replace(/^http/, "ws");
  } else if (typeof window !== "undefined") {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    wsUrl = `${protocol}//${window.location.hostname}:8000`;
  }

  if (typeof window !== "undefined" && window.location.protocol === "https:") {
    wsUrl = wsUrl.replace(/^ws:/, "wss:");
  }
  return wsUrl;
};

export const API_BASE_URL = getApiBaseUrl();
export const WS_BASE_URL = getWsBaseUrl();
export const API_V1 = `${API_BASE_URL}/api/v1`;

export const AUDIO_SAMPLE_RATE = 16000;

export const StatusLabels = {
  recording: "Recording",
  paused: "Paused",
  stopped: "Stopped",
  processing: "Processing",
  finalized: "Finalized",
  error: "Error",
  idle: "Idle",
} as const;
