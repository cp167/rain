// The WebSocket event protocol, mirrored from apps/api/events.py.
//
// Keep the two files in step: if the backend adds or changes an event, update
// this file too. TypeScript then flags every place in the UI that needs to
// handle the change.

export type AssistantState = "idle" | "listening" | "thinking" | "speaking";

// ---- Browser -> server ------------------------------------------------------

export type ClientEvent =
  | { type: "user_message"; text: string; timezone?: string }
  | { type: "interrupt" };

// ---- Server -> browser ------------------------------------------------------

type Base = { ts: number };

export type StateEvent = Base & { type: "state"; state: AssistantState };
export type TokenEvent = Base & { type: "token"; text: string };

export type ToolStartEvent = Base & {
  type: "tool_start";
  call_id: string;
  name: string;
  args: Record<string, unknown>;
};

export type ToolResultEvent = Base & {
  type: "tool_result";
  call_id: string;
  name: string;
  ok: boolean;
  summary: string;
  duration_ms: number;
};

export type MemoryHitEvent = Base & {
  type: "memory_hit";
  memory_id: string;
  text: string;
  score: number;
};

export type MetricsEvent = Base & {
  type: "metrics";
  ttft_ms: number | null;
  total_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  tool_calls: number;
  memory_ms: number | null;
  memories_used: number;
};

// Sent once when the socket opens: the saved conversation so far.
export type HistoryEvent = Base & {
  type: "history";
  messages: { role: "user" | "assistant"; text: string }[];
};

export type TodoItem = { id: string; text: string; done: boolean };

// Show or close an on-screen panel (currently: the to-do list).
export type PanelEvent = Base & {
  type: "panel";
  action: "show" | "close";
  kind: "todos" | null;
  title: string | null;
  items: TodoItem[];
  highlight_id: string | null;
};

export type ErrorEvent = Base & { type: "error"; message: string };
export type DoneEvent = Base & { type: "done" };

// A "discriminated union": checking `event.type` narrows the type, so inside
// `case "token":` TypeScript knows `event.text` exists.
export type ServerEvent =
  | StateEvent
  | TokenEvent
  | ToolStartEvent
  | ToolResultEvent
  | MemoryHitEvent
  | MetricsEvent
  | ErrorEvent
  | PanelEvent
  | HistoryEvent
  | DoneEvent;
