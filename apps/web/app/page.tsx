"use client";

// Day 1 interface: sign in, see who you are, and chat with Rain over the
// WebSocket. Deliberately plain — the futuristic HUD replaces this on Day 5,
// built on the same useRain() hook.

import { useEffect, useRef, useState } from "react";
import {
  CONNECT_URL,
  fetchMe,
  hasGoogleAccess,
  LOGIN_URL,
  logout,
  type Me,
} from "@/lib/api";
import type { ServerEvent } from "@/lib/events";
import { useRain } from "@/lib/useRain";
import { useVoice } from "@/lib/useVoice";

const STATE_LABEL: Record<string, string> = {
  idle: "Idle",
  listening: "Listening",
  thinking: "Thinking…",
  speaking: "Speaking",
};

// Friendly names for the tool cards.
const TOOL_LABEL: Record<string, string> = {
  get_weather: "Weather",
  save_note: "Save note",
  list_notes: "Notes",
  calendar_list_events: "Calendar",
  calendar_create_event: "Add event",
  gmail_search: "Gmail",
  gmail_read: "Read email",
  drive_search: "Drive",
  drive_read: "Read file",
  web_search: "Web search",
};

export default function Home() {
  // undefined = still checking, null = signed out
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  // The voice hook needs things from the chat hook (busy, send) and the chat
  // hook needs to pass events to the voice hook. A ref breaks that circle:
  // useRain calls whatever function the ref holds at that moment.
  const voiceEventRef = useRef<((event: ServerEvent) => void) | null>(null);

  const { connected, state, messages, busy, metrics, error, send, interrupt } =
    useRain({ onEvent: (event) => voiceEventRef.current?.(event) });

  const voice = useVoice({ busy, onTranscript: send });

  useEffect(() => {
    voiceEventRef.current = voice.handleEvent;
  }, [voice.handleEvent]);

  // What Rain is doing, from the user's point of view. The server's
  // "speaking" means text is being written; with voice on, what matters is
  // whether audio is actually playing or the mic is live.
  const displayState = voice.speaking
    ? "speaking"
    : voice.listening
      ? "listening"
      : state === "speaking" && voice.voiceOn
        ? "thinking"
        : state;

  function handleStop() {
    voice.stopSpeaking();
    if (busy) interrupt();
  }

  // Who is signed in? Also read the ?auth= flag the backend adds after the
  // Google redirect, then tidy it out of the address bar.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("auth") === "failed") {
      setAuthNotice("Sign-in didn't complete. Try again.");
    }
    if (params.has("auth")) {
      window.history.replaceState(null, "", window.location.pathname);
    }

    fetchMe()
      .then(setMe)
      .catch(() => {
        setMe(null);
        setAuthNotice("Can't reach the Rain backend. Is it running on port 8000?");
      });
  }, []);

  // Keep the newest message in view as tokens stream in.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  async function handleLogout() {
    await logout();
    setMe(null);
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    send(draft);
    setDraft("");
  }

  return (
    <main className="min-h-screen bg-neutral-950 text-neutral-100 flex flex-col">
      {/* Header */}
      <header className="flex items-center justify-between px-6 py-4 border-b border-neutral-800">
        <div className="flex items-center gap-3">
          <span className="text-lg font-semibold tracking-wide">Rain</span>
          <span className="flex items-center gap-2 text-xs text-neutral-400 font-mono">
            <span
              className={`h-2 w-2 rounded-full ${
                !connected
                  ? "bg-red-500"
                  : displayState === "idle"
                    ? "bg-emerald-500"
                    : "bg-cyan-400 animate-pulse"
              }`}
            />
            {connected ? STATE_LABEL[displayState] : "Disconnected"}
          </span>
        </div>

        {me === undefined ? null : me ? (
          <div className="flex items-center gap-3">
            {!hasGoogleAccess(me) && (
              <a
                href={CONNECT_URL}
                className="text-xs rounded-md border border-cyan-500/40 text-cyan-300 px-2.5 py-1 hover:bg-cyan-500/10"
              >
                Connect Google apps
              </a>
            )}
            {me.picture && (
              // Plain <img>: next/image would need Google's host allow-listed.
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={me.picture}
                alt=""
                referrerPolicy="no-referrer"
                className="h-8 w-8 rounded-full"
              />
            )}
            <span className="text-sm text-neutral-300">{me.name ?? me.email}</span>
            <button
              onClick={handleLogout}
              className="text-xs text-neutral-400 hover:text-neutral-100"
            >
              Sign out
            </button>
          </div>
        ) : (
          <a
            href={LOGIN_URL}
            className="text-sm rounded-md bg-neutral-100 text-neutral-900 px-3 py-1.5 hover:bg-white"
          >
            Sign in with Google
          </a>
        )}
      </header>

      {voice.voiceError && (
        <div className="px-6 py-2 text-sm bg-amber-500/10 text-amber-300 border-b border-amber-500/20">
          {voice.voiceError}
        </div>
      )}

      {authNotice && (
        <div className="px-6 py-2 text-sm bg-amber-500/10 text-amber-300 border-b border-amber-500/20">
          {authNotice}
        </div>
      )}

      {/* Conversation */}
      <section className="flex-1 overflow-y-auto px-6 py-6">
        <div className="mx-auto max-w-2xl space-y-4">
          {messages.length === 0 && (
            <p className="text-neutral-500 text-sm">
              {me ? `Hey ${me.name?.split(" ")[0] ?? "there"} — say something.` : "Say something."}
            </p>
          )}

          {messages.map((m) => (
            <div
              key={m.id}
              className={
                m.role === "user"
                  ? "flex flex-col items-end gap-1.5"
                  : "flex flex-col items-start gap-1.5"
              }
            >
              {/* Tool cards: one per tool call, updated live. */}
              {m.tools.map((tool) => (
                <div
                  key={tool.callId}
                  className="flex items-center gap-2 rounded-lg border border-neutral-800 bg-neutral-900/50 px-3 py-1.5 text-xs font-mono text-neutral-400"
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      tool.status === "running"
                        ? "bg-cyan-400 animate-pulse"
                        : tool.status === "ok"
                          ? "bg-emerald-500"
                          : "bg-red-500"
                    }`}
                  />
                  <span className="text-neutral-300">{TOOL_LABEL[tool.name] ?? tool.name}</span>
                  {tool.summary && <span>· {tool.summary}</span>}
                  {tool.durationMs !== null && (
                    <span className="text-neutral-600">{tool.durationMs} ms</span>
                  )}
                </div>
              ))}

              {(m.text || m.tools.length === 0) && (
                <div
                  className={`max-w-[80%] rounded-2xl px-4 py-2 text-sm leading-relaxed whitespace-pre-wrap ${
                    m.role === "user"
                      ? "bg-cyan-500/15 text-cyan-50"
                      : "bg-neutral-900 text-neutral-200"
                  }`}
                >
                  {m.text || <span className="text-neutral-500">…</span>}
                </div>
              )}
            </div>
          ))}

          {error && <p className="text-sm text-red-400">{error}</p>}
          <div ref={bottomRef} />
        </div>
      </section>

      {/* Input + metrics */}
      <footer className="border-t border-neutral-800 px-6 py-4">
        <form onSubmit={handleSubmit} className="mx-auto max-w-2xl flex gap-2">
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder={
              !connected
                ? "Connecting…"
                : voice.interim
                  ? voice.interim
                  : voice.listening
                    ? "Listening… just talk"
                    : "Message Rain"
            }
            disabled={!connected}
            className="flex-1 rounded-lg bg-neutral-900 border border-neutral-800 px-3 py-2 text-sm outline-none focus:border-cyan-500/60 disabled:opacity-50"
          />
          {voice.supported && (
            <button
              type="button"
              onClick={voice.toggleVoice}
              disabled={!connected}
              title={voice.voiceOn ? "Turn voice off" : "Talk to Rain"}
              className={`rounded-lg px-3 text-sm border disabled:opacity-40 ${
                voice.voiceOn
                  ? "border-cyan-400 bg-cyan-500/20 text-cyan-200"
                  : "border-neutral-800 bg-neutral-900 text-neutral-400 hover:text-neutral-100"
              }`}
            >
              {voice.voiceOn ? "Voice on" : "Voice"}
            </button>
          )}
          {busy || voice.speaking ? (
            <button
              type="button"
              onClick={handleStop}
              className="rounded-lg px-4 text-sm bg-neutral-800 hover:bg-neutral-700"
            >
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!connected || !draft.trim()}
              className="rounded-lg px-4 text-sm bg-cyan-500 text-neutral-950 font-medium disabled:opacity-40"
            >
              Send
            </button>
          )}
        </form>

        {metrics && (
          <p className="mx-auto max-w-2xl mt-2 text-xs font-mono text-neutral-500">
            first token {metrics.ttftMs ?? "–"} ms · total {metrics.totalMs ?? "–"} ms · tokens{" "}
            {metrics.inputTokens ?? "–"} in / {metrics.outputTokens ?? "–"} out
            {metrics.toolCalls > 0 && ` · ${metrics.toolCalls} tool ${metrics.toolCalls === 1 ? "call" : "calls"}`}
          </p>
        )}
      </footer>
    </main>
  );
}
