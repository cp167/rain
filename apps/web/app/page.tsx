"use client";

// Rain's interface. Voice comes first: the orb fills the screen, you tap it
// and talk. A button in the header switches to a text chat of the same
// conversation. Both views are drawn from the same two hooks:
//   useRain()  - the connection to the backend and the conversation
//   useVoice() - the microphone and Rain's spoken voice

import { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import BootSequence, { type BootCheck } from "@/components/BootSequence";
import ICloudConnect from "@/components/ICloudConnect";
import Orb from "@/components/Orb";
import MetricsStrip from "@/components/MetricsStrip";
import TodoPanel from "@/components/TodoPanel";
import { supportsWebGL } from "@/lib/webgl";
import {
  CONNECT_URL,
  fetchMe,
  hasGoogleAccess,
  LOGIN_URL,
  logout,
  type Me,
} from "@/lib/api";
import type { AssistantState, ServerEvent } from "@/lib/events";
import { useRain, type RecalledMemory, type ToolActivity } from "@/lib/useRain";
import { useVoice } from "@/lib/useVoice";
import { useWakeWord, type WakeStats } from "@/lib/useWakeWord";

const STATE_LABEL: Record<AssistantState, string> = {
  idle: "Idle",
  listening: "Listening",
  thinking: "Thinking…",
  speaking: "Speaking",
};

// The liquid orb pulls in three.js (several hundred KB), so it's loaded only
// in the browser and only when needed, as a separate download.
const LiquidOrb = dynamic(() => import("@/components/LiquidOrb"), {
  ssr: false,
  loading: () => <div className="h-[220px] w-[220px]" />,
});

// Friendly names for the tool cards.
const TOOL_LABEL: Record<string, string> = {
  get_weather: "Weather",
  save_note: "Save note",
  list_notes: "Notes",
  calendar_list_events: "Calendar",
  calendar_create_event: "Add event",
  gmail_search: "Gmail",
  gmail_read: "Read email",
  todo_add: "Add to-do",
  todo_list: "To-dos",
  todo_complete: "Done",
  todo_remove: "Remove to-do",
  close_panel: "Close panel",
  drive_search: "Drive",
  drive_read: "Read file",
  web_search: "Web search",
};

// Memories Rain recalled for this reply: what it "remembered" to answer.
function MemoryChips({ memories }: { memories: RecalledMemory[] }) {
  return (
    <>
      {memories.map((memory) => (
        <div
          key={memory.id}
          title={`Match ${Math.round(memory.score * 100)}%`}
          className="flex max-w-full items-center gap-2 rounded-lg border border-violet-500/25 bg-violet-500/5 px-3 py-1.5 text-xs text-violet-200/80"
        >
          <span className="font-mono text-[10px] uppercase tracking-wider text-violet-300/70">
            Remembered
          </span>
          <span className="truncate">{memory.text}</span>
        </div>
      ))}
    </>
  );
}

// One small card per tool call, updated live as the tool runs.
function ToolCards({ tools }: { tools: ToolActivity[] }) {
  return (
    <>
      {tools.map((tool) => (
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
    </>
  );
}

export default function Home() {
  // undefined = still checking, null = signed out
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [mode, setMode] = useState<"voice" | "chat">("voice");
  const [draft, setDraft] = useState("");
  // Open the page with ?debug=1 to see the wake word's live score.
  const [debug, setDebug] = useState(false);
  const [wakeScore, setWakeScore] = useState(0);
  const [bestWakeScore, setBestWakeScore] = useState(0);
  const [wakeStats, setWakeStats] = useState<WakeStats | null>(null);

  // The wake word's mute switch, like the microphone button on a smart
  // speaker. Remembered in this browser between visits.
  const [wakeMuted, setWakeMuted] = useState(false);
  useEffect(() => {
    try {
      setWakeMuted(localStorage.getItem("rain.wakeMuted") === "1");
    } catch {
      // Storage can be unavailable (private windows, some embeds); default on.
    }
  }, []);

  function toggleWakeMuted() {
    const next = !wakeMuted;
    setWakeMuted(next);
    try {
      localStorage.setItem("rain.wakeMuted", next ? "1" : "0");
    } catch {
      // Not remembered, but still applies for this visit.
    }
  }
  const bottomRef = useRef<HTMLDivElement>(null);

  // The voice hook needs things from the chat hook (busy, send) and the chat
  // hook needs to pass events to the voice hook. A ref breaks that circle:
  // useRain calls whatever function the ref holds at that moment.
  const voiceEventRef = useRef<((event: ServerEvent) => void) | null>(null);

  const { connected, state, messages, busy, metrics, error, panel, send, interrupt, closePanel } =
    useRain({ onEvent: (event) => voiceEventRef.current?.(event) });

  const [showICloud, setShowICloud] = useState(false);

  // Liquid orb if the browser can draw 3D; the 2D orb otherwise.
  const [use3D, setUse3D] = useState(false);
  useEffect(() => setUse3D(supportsWebGL()), []);

  // Size the orb to the window, so the reply text below it always fits.
  const [orbSize, setOrbSize] = useState(420);
  useEffect(() => {
    const fit = () => setOrbSize(Math.round(Math.max(220, Math.min(440, window.innerHeight * 0.42))));
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);

  // The boot screen shows once per browser session.
  const [booting, setBooting] = useState(false);
  useEffect(() => {
    try {
      if (!sessionStorage.getItem("rain.booted")) setBooting(true);
    } catch {
      // Storage unavailable: skip the boot screen.
    }
  }, []);
  const finishBoot = useCallback(() => {
    setBooting(false);
    try {
      sessionStorage.setItem("rain.booted", "1");
    } catch {
      // Not remembered; it just shows again next time.
    }
  }, []);

  const voice = useVoice({ busy, onTranscript: send, onInterrupt: interrupt });

  useEffect(() => {
    voiceEventRef.current = voice.handleEvent;
  }, [voice.handleEvent]);

  // Whenever no conversation is running, listen (in the browser only) for
  // the wake phrase, from the moment the page opens.
  const wake = useWakeWord({
    enabled: !voice.voiceOn && connected && voice.supported && !wakeMuted,
    onWake: voice.startFromWake,
  });

  useEffect(() => {
    setDebug(new URLSearchParams(window.location.search).has("debug"));
  }, []);

  // Refresh the debug readout a few times a second.
  useEffect(() => {
    if (!debug) return;
    const timer = setInterval(() => {
      const score = wake.getPeakScore();
      setWakeScore(score);
      setBestWakeScore((best) => Math.max(best, score));
      setWakeStats(wake.getStats());
    }, 150);
    return () => clearInterval(timer);
  }, [debug, wake]);

  // What Rain is doing, from the user's point of view. The server's
  // "speaking" means text is being written; with voice on, what matters is
  // whether audio is actually playing or the mic is live.
  const displayState: AssistantState = voice.speaking
    ? "speaking"
    : voice.listening
      ? "listening"
      : state === "speaking" && voice.voiceOn
        ? "thinking"
        : state;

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

  // In chat view, keep the newest message in sight as tokens stream in.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, mode]);

  async function handleLogout() {
    await logout();
    setMe(null);
  }

  function submitDraft() {
    if (!draft.trim() || busy) return;
    send(draft);
    setDraft("");
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    submitDraft();
  }

  // Enter sends, Shift+Enter starts a new line. The isComposing check leaves
  // Enter alone while an input method (for Hindi typing, for example) is
  // still choosing characters.
  function handleDraftKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submitDraft();
    }
  }

  // Grow the text box with its contents, up to about eight lines, then scroll.
  const draftRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const box = draftRef.current;
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, 200)}px`;
  }, [draft, mode]);

  function handleStop() {
    voice.stopSpeaking();
    if (busy) interrupt();
  }

  // The orb is one button with three jobs, depending on the moment.
  function handleOrbClick() {
    if (!voice.voiceOn) {
      void voice.toggleVoice(); // start talking
    } else if (busy || voice.speaking) {
      handleStop(); // cut Rain off
    } else {
      void voice.toggleVoice(); // end the conversation; the wake word takes over
    }
  }

  const lastUser = [...messages].reverse().find((m) => m.role === "user");
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");

  const orbHint = !voice.supported
    ? "This browser can't record audio. Use Chat instead."
    : !connected
      ? "Connecting…"
      : !voice.voiceOn
        ? wakeMuted
          ? `"${wake.phrase}" is muted. Tap the orb to talk`
          : wake.needsGesture
            ? `Click anywhere to turn on "${wake.phrase}"`
            : wake.checking
              ? "Was that for me?…"
              : wake.ready
                ? `Say "${wake.phrase}" or tap the orb`
                : "Tap the orb to talk"
        : busy || voice.speaking
          ? "Just talk, or tap, to interrupt"
          : "Listening. Tap to end";

  // What the boot screen reports: each line is a real status.
  const bootChecks: BootCheck[] = [
    { label: "Core link", ok: connected ? true : null, detail: "online" },
    {
      label: "Identity",
      ok: me === undefined ? null : Boolean(me),
      detail: me ? (me.name ?? me.email) : "not signed in",
    },
    {
      label: "Google apps",
      ok: me === undefined ? null : Boolean(me && hasGoogleAccess(me)),
      detail: me && hasGoogleAccess(me) ? "linked" : "not linked",
    },
    {
      label: "iCloud calendar",
      ok: me === undefined ? null : Boolean(me?.icloud),
      detail: me?.icloud ? "linked" : "not linked",
    },
    {
      label: "Memory",
      ok: me === undefined ? null : Boolean(me?.onboarding_done),
      detail: me?.onboarding_done ? "loaded" : "not set up",
    },
    { label: "Voice", ok: voice.supported, detail: voice.supported ? "ready" : "unavailable" },
    {
      label: "Wake word",
      ok: wakeMuted ? false : wake.ready || wake.needsGesture ? true : null,
      detail: wakeMuted ? "muted" : `"${wake.phrase}"`,
    },
  ];

  return (
    <main className="h-screen bg-neutral-950 text-neutral-100 flex flex-col">
      {booting && <BootSequence checks={bootChecks} onDone={finishBoot} />}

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

        <div className="flex items-center gap-3">
          {voice.supported && (
            <button
              onClick={toggleWakeMuted}
              title={wakeMuted ? "Turn the wake word back on" : "Stop listening for the wake word"}
              className={`flex items-center gap-1.5 text-xs rounded-md border px-2.5 py-1 ${
                wakeMuted
                  ? "border-red-500/50 text-red-300 hover:bg-red-500/10"
                  : "border-neutral-700 text-neutral-300 hover:bg-neutral-800"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${wakeMuted ? "bg-red-500" : "bg-emerald-500"}`}
              />
              {wakeMuted ? "Wake word off" : "Wake word on"}
            </button>
          )}
          <button
            onClick={() => setMode(mode === "voice" ? "chat" : "voice")}
            className="text-xs rounded-md border border-neutral-700 text-neutral-300 px-2.5 py-1 hover:bg-neutral-800"
          >
            {mode === "voice" ? "Chat" : "Voice"}
          </button>

          {me === undefined ? null : me ? (
            <>
              {!me.onboarding_done && (
                <Link
                  href="/onboarding"
                  className="text-xs rounded-md bg-cyan-500 px-2.5 py-1 font-medium text-neutral-950 hover:bg-cyan-400"
                >
                  Set up Rain
                </Link>
              )}
              <Link
                href="/memories"
                className="text-xs rounded-md border border-neutral-700 text-neutral-300 px-2.5 py-1 hover:bg-neutral-800"
              >
                Memory
              </Link>
              <button
                onClick={() => setShowICloud(true)}
                className={`text-xs rounded-md border px-2.5 py-1 ${
                  me.icloud
                    ? "border-neutral-700 text-neutral-400 hover:bg-neutral-800"
                    : "border-cyan-500/40 text-cyan-300 hover:bg-cyan-500/10"
                }`}
              >
                {me.icloud ? "iCloud ✓" : "Connect iCloud"}
              </button>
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
            </>
          ) : (
            <a
              href={LOGIN_URL}
              className="text-sm rounded-md bg-neutral-100 text-neutral-900 px-3 py-1.5 hover:bg-white"
            >
              Sign in with Google
            </a>
          )}
        </div>
      </header>

      {(voice.voiceError || wake.wakeError || authNotice) && (
        <div className="px-6 py-2 text-sm bg-amber-500/10 text-amber-300 border-b border-amber-500/20">
          {voice.voiceError ?? wake.wakeError ?? authNotice}
        </div>
      )}

      {mode === "voice" ? (
        /* ---- Voice view: the HUD ---- */
        <section className="relative flex-1 min-h-0 overflow-hidden">
          <div className="rain-grid pointer-events-none absolute inset-0" />

          {/* Left rail: what Rain used for the latest reply, live. */}
          <aside className="absolute left-6 top-6 bottom-6 hidden w-72 flex-col gap-2 overflow-y-auto lg:flex">
            <p className="font-mono text-[10px] uppercase tracking-[0.3em] text-cyan-300/60">Activity</p>
            {lastAssistant && (lastAssistant.tools.length > 0 || lastAssistant.memories.length > 0) ? (
              <div className="flex flex-col items-start gap-2">
                <MemoryChips memories={lastAssistant.memories} />
                <ToolCards tools={lastAssistant.tools} />
              </div>
            ) : (
              <p className="font-mono text-xs text-neutral-600">No tools or memories used yet.</p>
            )}
          </aside>

          <div className="relative flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
            <button
              onClick={handleOrbClick}
              disabled={!connected || !voice.supported}
              aria-label={orbHint}
              className="rain-brackets rounded-sm p-2 outline-none cursor-pointer disabled:cursor-default disabled:opacity-50"
            >
              {use3D ? (
                <LiquidOrb state={displayState} active={voice.voiceOn} getLevel={voice.getLevel} size={orbSize} />
              ) : (
                <Orb state={displayState} active={voice.voiceOn} getLevel={voice.getLevel} size={orbSize} />
              )}
            </button>

            <p className="text-xs font-mono uppercase tracking-[0.2em] text-neutral-500">
              {orbHint}
            </p>
            {debug && (
              <div className="text-xs font-mono text-amber-300/80 space-y-0.5">
                <p>
                  {wake.ready
                    ? `wake score now ${wakeScore.toFixed(3)} · best ${bestWakeScore.toFixed(3)} · fires at ${wake.threshold}`
                    : "wake word detector not running"}
                </p>
                {wakeStats && (
                  <p>
                    {`stage 1 fired ${wakeStats.fired} · woke ${wakeStats.woke} · rejected ${wakeStats.rejected}`}
                    {wakeStats.lastHeard !== null && ` · last heard "${wakeStats.lastHeard}"`}
                  </p>
                )}
              </div>
            )}

            {/* What you said (live while you speak). */}
            <p className="min-h-5 max-w-xl text-sm text-neutral-500">
              {voice.interim || lastUser?.text || ""}
            </p>

            {/* On narrow screens the left rail is hidden, so show these here. */}
            {lastAssistant && (lastAssistant.tools.length > 0 || lastAssistant.memories.length > 0) && (
              <div className="flex max-w-2xl flex-wrap justify-center gap-2 lg:hidden">
                <MemoryChips memories={lastAssistant.memories} />
                <ToolCards tools={lastAssistant.tools} />
              </div>
            )}

            {/* What Rain is saying. */}
            <p className="max-w-2xl max-h-40 overflow-y-auto text-lg leading-relaxed text-neutral-100 whitespace-pre-wrap">
              {/* With voice on, show only what has been spoken so far, so the
                  words appear in step with Rain's voice. */}
              {voice.voiceOn ? voice.spokenText : (lastAssistant?.text ?? "")}
            </p>

            {error && <p className="text-sm text-red-400">{error}</p>}
          </div>
        </section>
      ) : (
        /* ---- Chat view: the full conversation and a text box ---- */
        <>
          <section className="flex-1 min-h-0 overflow-y-auto px-6 py-6">
            <div className="mx-auto max-w-2xl space-y-4">
              {messages.length === 0 && (
                <p className="text-neutral-500 text-sm">
                  {me ? `Hey ${me.name?.split(" ")[0] ?? "there"}, say something.` : "Say something."}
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
                  <MemoryChips memories={m.memories} />
                  <ToolCards tools={m.tools} />

                  {(m.text || (m.tools.length === 0 && m.memories.length === 0)) && (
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

          <div className="border-t border-neutral-800 px-6 pt-4">
            <form onSubmit={handleSubmit} className="mx-auto max-w-2xl flex items-end gap-2">
              <textarea
                ref={draftRef}
                rows={1}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={handleDraftKeyDown}
                placeholder={connected ? "Message Rain (Shift+Enter for a new line)" : "Connecting…"}
                disabled={!connected}
                className="flex-1 resize-none rounded-lg bg-neutral-900 border border-neutral-800 px-3 py-2 text-sm leading-relaxed outline-none focus:border-cyan-500/60 disabled:opacity-50"
              />
              {busy || voice.speaking ? (
                <button
                  type="button"
                  onClick={handleStop}
                  className="rounded-lg px-4 py-2 text-sm bg-neutral-800 hover:bg-neutral-700"
                >
                  Stop
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!connected || !draft.trim()}
                  className="rounded-lg px-4 py-2 text-sm bg-cyan-500 text-neutral-950 font-medium disabled:opacity-40"
                >
                  Send
                </button>
              )}
            </form>
          </div>
        </>
      )}

      {/* Metrics for the last turn */}
      <footer className="px-6 py-3">
        {mode === "voice" ? (
          <MetricsStrip metrics={metrics} />
        ) : (
        <p className="mx-auto max-w-2xl min-h-4 text-center text-xs font-mono text-neutral-600">
          {metrics &&
            `first token ${metrics.ttftMs ?? "–"} ms · total ${metrics.totalMs ?? "–"} ms · tokens ${
              metrics.inputTokens ?? "–"
            } in / ${metrics.outputTokens ?? "–"} out${
              metrics.toolCalls > 0
                ? ` · ${metrics.toolCalls} tool ${metrics.toolCalls === 1 ? "call" : "calls"}`
                : ""
            }${
              metrics.memoriesUsed > 0
                ? ` · ${metrics.memoriesUsed} ${metrics.memoriesUsed === 1 ? "memory" : "memories"} (${metrics.memoryMs} ms)`
                : ""
            }`}
        </p>
        )}
      </footer>
      <TodoPanel panel={panel} onClose={closePanel} />

      {showICloud && me && (
        <ICloudConnect
          connected={me.icloud}
          onClose={() => setShowICloud(false)}
          onChange={(isConnected) => setMe({ ...me, icloud: isConnected })}
        />
      )}
    </main>
  );
}
