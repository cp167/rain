// Talking to the Rain backend over plain HTTP: sign-in state and sign-out.
// The live conversation goes over the WebSocket instead (see useRain.ts).

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Same host, but the ws:// scheme. https -> wss in production.
export const WS_URL = API_URL.replace(/^http/, "ws") + "/ws";

// Second-stage wake word check (see apps/api/wake.py).
export const WAKE_VERIFY_URL = `${API_URL}/wake/verify`;

// Speech recognition: microphone audio goes up, transcripts come back.
export const STT_URL = API_URL.replace(/^http/, "ws") + "/stt";

export type Me = {
  id: string;
  email: string;
  name: string | null;
  picture: string | null;
  scopes: string[];
  icloud: boolean; // iCloud Calendar connected
  onboarding_done: boolean; // answered the setup questions
};

// `credentials: "include"` makes the browser send the session cookie set by
// the backend. Without it, cross-origin requests go out anonymous and every
// call looks signed out.
export async function fetchMe(): Promise<Me | null> {
  const res = await fetch(`${API_URL}/auth/me`, { credentials: "include" });
  if (res.status === 401) return null;
  if (!res.ok) throw new Error(`/auth/me failed: ${res.status}`);
  return res.json();
}

// Connect iCloud Calendar with an Apple ID and an app-specific password.
// Returns the calendar names found, or throws with a message to show.
export async function connectICloud(appleId: string, appPassword: string): Promise<string[]> {
  const res = await fetch(`${API_URL}/icloud/connect`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({ apple_id: appleId, app_password: appPassword }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "Check the Apple ID and password.";
    throw new Error(detail);
  }
  return body.calendars ?? [];
}

export async function disconnectICloud(): Promise<void> {
  await fetch(`${API_URL}/icloud/connect`, { method: "DELETE", credentials: "include" });
}

export async function logout(): Promise<void> {
  await fetch(`${API_URL}/auth/logout`, {
    method: "POST",
    credentials: "include",
  });
}

// Sign-in is a full-page navigation, not a fetch: the user has to actually
// see Google's consent screen.
export const LOGIN_URL = `${API_URL}/auth/google/login`;

// ---- Google apps access ------------------------------------------------

// Same sign-in route, but also asks Google for Calendar, Gmail and Drive
// permission.
export const CONNECT_URL = `${API_URL}/auth/google/login?connect=true`;

// Must match apps/api/scopes.py.
const CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events";
const GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly";
const DRIVE_READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly";

// Has this user granted all of them? Google lets people untick permissions on the
// consent screen, so check what was actually granted, not what was asked for.
export function hasGoogleAccess(me: Me): boolean {
  return [CALENDAR_SCOPE, GMAIL_READ_SCOPE, DRIVE_READ_SCOPE].every((scope) =>
    me.scopes.includes(scope),
  );
}

// ---- Memory and onboarding ---------------------------------------------------

export type StoredMemory = {
  id: string;
  text: string;
  kind: string;
  source: "conversation" | "onboarding" | "user";
  updated_at: string;
  use_count: number;
};

export type MemoryPage = {
  preferred_name: string | null;
  style: string | null;
  style_updated_at: string | null;
  onboarding_done: boolean;
  memories: StoredMemory[];
};

export type OnboardingQuestion = { key: string; question: string; placeholder: string };

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    credentials: "include",
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) throw new Error(`${path} failed: ${res.status}`);
  return res.json();
}

export const getMemories = () => call<MemoryPage>("/memories");

export const editMemory = (id: string, text: string) =>
  call(`/memories/${id}`, { method: "PATCH", body: JSON.stringify({ text }) });

export const deleteMemory = (id: string) => call(`/memories/${id}`, { method: "DELETE" });

export const resetStyle = () => call("/profile/style", { method: "DELETE" });

export const getOnboardingQuestions = () =>
  call<{ questions: OnboardingQuestion[] }>("/onboarding/questions");

export const submitOnboarding = (answers: Record<string, string>, writingSample: string) =>
  call<{ saved: number; style_learned: boolean }>("/onboarding", {
    method: "POST",
    body: JSON.stringify({ answers, writing_sample: writingSample }),
  });
