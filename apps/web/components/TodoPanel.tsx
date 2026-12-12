"use client";

// The to-do list panel: a card in the top-right corner that appears when
// Rain adds, ticks off or reads out a to-do, and stays until closed (by
// voice, "okay, you can close this", or the × button).
//
// The item that just changed (highlightId) animates in, so you can watch
// Rain add it. Animations are plain CSS, defined in globals.css.

import { useEffect, useState } from "react";
import type { PanelEvent } from "@/lib/events";

type Props = {
  panel: PanelEvent | null;
  onClose: () => void;
};

// How long the closing animation runs before the card is removed.
const EXIT_MS = 220;

export default function TodoPanel({ panel, onClose }: Props) {
  // Keep showing the last panel while it animates out.
  const [shown, setShown] = useState<PanelEvent | null>(panel);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    if (panel) {
      setShown(panel);
      setLeaving(false);
      return;
    }
    setLeaving(true);
    const timer = setTimeout(() => setShown(null), EXIT_MS);
    return () => clearTimeout(timer);
  }, [panel]);

  if (!shown || shown.kind !== "todos") return null;

  const open = shown.items.filter((item) => !item.done).length;

  return (
    <aside
      role="status"
      aria-live="polite"
      className={`fixed right-6 top-20 z-40 w-80 rounded-2xl border border-cyan-400/25 bg-neutral-950/80 p-4 shadow-[0_0_40px_-10px_rgba(34,211,238,0.45)] backdrop-blur-md ${
        leaving ? "rain-panel-out" : "rain-panel-in"
      }`}
    >
      <div className="mb-3 flex items-start justify-between gap-3">
        <div>
          <p className="text-[10px] font-mono uppercase tracking-[0.25em] text-cyan-300/70">
            Rain
          </p>
          <h2 className="text-sm font-semibold text-neutral-100">{shown.title}</h2>
          <p className="text-xs text-neutral-500">
            {open === 0 ? "All clear" : `${open} to go`}
          </p>
        </div>
        <button
          onClick={onClose}
          aria-label="Close"
          className="rounded-md px-1.5 text-neutral-500 hover:bg-neutral-800 hover:text-neutral-200"
        >
          ×
        </button>
      </div>

      {shown.items.length === 0 ? (
        <p className="py-2 text-sm text-neutral-500">Nothing on this list.</p>
      ) : (
        <ul className="max-h-80 space-y-1.5 overflow-y-auto pr-1">
          {shown.items.map((item) => {
            const isNew = item.id === shown.highlight_id;
            return (
              <li
                // Changing the key when highlighted restarts the animation,
                // even if the same item is highlighted twice in a row.
                key={isNew ? `${item.id}-${shown.ts}` : item.id}
                className={`flex items-start gap-2.5 rounded-lg px-2 py-1.5 text-sm ${
                  isNew ? "rain-item-new" : ""
                }`}
              >
                <span
                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border text-[10px] ${
                    item.done
                      ? "border-emerald-400 bg-emerald-400/20 text-emerald-300"
                      : "border-neutral-600"
                  }`}
                >
                  {item.done ? "✓" : ""}
                </span>
                <span
                  className={
                    item.done ? "text-neutral-500 line-through decoration-neutral-600" : "text-neutral-200"
                  }
                >
                  {item.text}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
