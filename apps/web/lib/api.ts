// Talking to the Rain backend over plain HTTP: sign-in state and sign-out.
// The live conversation goes over the WebSocket instead (see useRain.ts).

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Same host, but the ws:// scheme. https -> wss in production.
export const WS_URL = API_URL.replace(/^http/, "ws") + "/ws";

// Speech recognition: microphone audio goes up, transcripts come back.
export const STT_URL = API_URL.replace(/^http/, "ws") + "/stt";

export type Me = {
  id: string;
  email: string;
  name: string | null;
  picture: string | null;
  scopes: string[];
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
