"use client";

// One React hook that owns the WebSocket connection and turns the stream of
// server events into state the UI can render. Components never touch the
// socket directly; they read this hook's state and call send()/interrupt().

import { useCallback, useEffect, useRef, useState } from "react";
import { WS_URL } from "./api";
import type { AssistantState, ClientEvent, PanelEvent, ServerEvent } from "./events";

// One tool call made while producing a reply, shown as a small card.
export type ToolActivity = {
  callId: string;
  name: string;
  status: "running" | "ok" | "failed";
  summary: string | null;
  durationMs: number | null;
};

// A memory Rain recalled while answering, shown as a small chip.
export type RecalledMemory = { id: string; text: string; score: number };

export type Message = {
  id: string;
  role: "user" | "assistant";
  text: string;
  tools: ToolActivity[];
  memories: RecalledMemory[];
};

export type TurnMetrics = {
  ttftMs: number | null;
  totalMs: number | null;
  inputTokens: number | null;
  outputTokens: number | null;
  toolCalls: number;
  memoryMs: number | null;
  memoriesUsed: number;
};

const RECONNECT_DELAY_MS = 1500;

type Options = {
  // Called with every event from the server, as well as updating the state
  // below. The voice layer uses this to speak text as it streams in.
  onEvent?: (event: ServerEvent) => void;
};

export function useRain({ onEvent }: Options = {}) {
  const socketRef = useRef<WebSocket | null>(null);

  // Kept in a ref so the socket, which is set up once, always calls the
  // newest version of the callback.
  const onEventRef = useRef(onEvent);
  useEffect(() => {
    onEventRef.current = onEvent;
  }, [onEvent]);

  const [connected, setConnected] = useState(false);
  const [state, setState] = useState<AssistantState>("idle");
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false); // a turn is in progress
  const [metrics, setMetrics] = useState<TurnMetrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The panel on screen right now (the to-do list), or null.
  const [panel, setPanel] = useState<PanelEvent | null>(null);

  useEffect(() => {
    // Set on cleanup so a socket closing because we closed it doesn't
    // trigger a reconnect.
    let stopped = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;

    // Every streamed update changes the assistant message at the end of the
    // list: more text, a new tool card, or a finished tool card.
    function updateLastAssistant(change: (message: Message) => Message) {
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        if (!last || last.role !== "assistant") return prev;
        return [...prev.slice(0, -1), change(last)];
      });
    }

    function handle(event: ServerEvent) {
      onEventRef.current?.(event);

      switch (event.type) {
        case "state":
          setState(event.state);
          break;

        case "token":
          updateLastAssistant((message) => ({
            ...message,
            text: message.text + event.text,
          }));
          break;

        case "tool_start":
          // Add a "running" card to the assistant message being built.
          updateLastAssistant((message) => ({
            ...message,
            tools: [
              ...message.tools,
              {
                callId: event.call_id,
                name: event.name,
                status: "running",
                summary: null,
                durationMs: null,
              },
            ],
          }));
          break;

        case "tool_result":
          // Find that card by its call id and fill in how it went.
          updateLastAssistant((message) => ({
            ...message,
            tools: message.tools.map((tool) =>
              tool.callId === event.call_id
                ? {
                    ...tool,
                    status: event.ok ? "ok" : "failed",
                    summary: event.summary,
                    durationMs: event.duration_ms,
                  }
                : tool,
            ),
          }));
          break;

        case "history":
          // A refreshed page picks up the saved conversation.
          setMessages(
            event.messages.map((m) => ({
              id: crypto.randomUUID(),
              role: m.role,
              text: m.text,
              tools: [],
              memories: [],
            })),
          );
          break;

        case "memory_hit":
          updateLastAssistant((message) => ({
            ...message,
            memories: [
              ...message.memories,
              { id: event.memory_id, text: event.text, score: event.score },
            ],
          }));
          break;

        case "panel":
          setPanel(event.action === "show" ? event : null);
          break;

        case "metrics":
          setMetrics({
            ttftMs: event.ttft_ms,
            totalMs: event.total_ms,
            inputTokens: event.input_tokens,
            outputTokens: event.output_tokens,
            toolCalls: event.tool_calls,
            memoryMs: event.memory_ms,
            memoriesUsed: event.memories_used,
          });
          break;

        case "error":
          setError(event.message);
          break;

        case "done":
          setBusy(false);
          // Drop the placeholder if the turn produced no text (e.g. an error).
          setMessages((prev) => {
            const last = prev[prev.length - 1];
            return last?.role === "assistant" &&
              last.text === "" &&
              last.tools.length === 0 &&
              last.memories.length === 0
              ? prev.slice(0, -1)
              : prev;
          });
          break;

        default:
          break;
      }
    }

    function connect() {
      const socket = new WebSocket(WS_URL);
      socketRef.current = socket;

      socket.onopen = () => {
        setConnected(true);
        setError(null);
      };

      socket.onmessage = (msg) => {
        try {
          handle(JSON.parse(msg.data) as ServerEvent);
        } catch {
          console.error("Unreadable event from server:", msg.data);
        }
      };

      socket.onclose = () => {
        setConnected(false);
        setBusy(false);
        setState("idle");
        if (!stopped) retryTimer = setTimeout(connect, RECONNECT_DELAY_MS);
      };
    }

    connect();

    return () => {
      stopped = true;
      clearTimeout(retryTimer);
      socketRef.current?.close();
    };
  }, []);

  const sendEvent = useCallback((event: ClientEvent) => {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(event));
    }
  }, []);

  const send = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || busy) return;

      setError(null);
      setBusy(true);
      // Add the user's message and an empty assistant message that tokens
      // will stream into.
      setMessages((prev) => [
        ...prev,
        { id: crypto.randomUUID(), role: "user", text: trimmed, tools: [], memories: [] },
        { id: crypto.randomUUID(), role: "assistant", text: "", tools: [], memories: [] },
      ]);
      sendEvent({
        type: "user_message",
        text: trimmed,
        // The browser knows the user's timezone; the server doesn't.
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      });
    },
    [busy, sendEvent],
  );

  const interrupt = useCallback(() => {
    sendEvent({ type: "interrupt" });
  }, [sendEvent]);

  // Close the panel from the interface (its close button).
  const closePanel = useCallback(() => setPanel(null), []);

  return {
    connected,
    state,
    messages,
    busy,
    metrics,
    error,
    panel,
    send,
    interrupt,
    closePanel,
  };
}
