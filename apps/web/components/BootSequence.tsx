"use client";

// The start-up screen: Rain "booting", listing its systems one by one.
//
// Every line reports a real check, not a scripted one: whether the backend
// connection is up, who is signed in, which accounts are connected, whether
// the microphone and wake word are available. It finishes when the checks
// have settled (or after a few seconds), shows once per browser session,
// and a click skips it.

import { useEffect, useState } from "react";

export type BootCheck = {
  label: string;
  // null while still being checked.
  ok: boolean | null;
  detail: string;
};

type Props = {
  checks: BootCheck[];
  onDone: () => void;
};

const LINE_MS = 170; // gap between lines appearing
const HOLD_MS = 700; // pause on the finished list before fading
const MAX_WAIT_MS = 4500; // never hold the user up longer than this

export default function BootSequence({ checks, onDone }: Props) {
  const [shown, setShown] = useState(0);
  const [leaving, setLeaving] = useState(false);

  // Reveal the lines one at a time.
  useEffect(() => {
    if (shown >= checks.length) return;
    const timer = setTimeout(() => setShown((n) => n + 1), LINE_MS);
    return () => clearTimeout(timer);
  }, [shown, checks.length]);

  const settled = checks.every((check) => check.ok !== null);
  const allShown = shown >= checks.length;

  // Finish once everything is shown and checked, or after the time limit.
  useEffect(() => {
    const finish = () => {
      setLeaving(true);
      setTimeout(onDone, 450);
    };
    if (allShown && settled) {
      const timer = setTimeout(finish, HOLD_MS);
      return () => clearTimeout(timer);
    }
    const limit = setTimeout(finish, MAX_WAIT_MS);
    return () => clearTimeout(limit);
  }, [allShown, settled, onDone]);

  return (
    <div
      onClick={() => {
        setLeaving(true);
        setTimeout(onDone, 300);
      }}
      className={`fixed inset-0 z-[60] flex cursor-pointer items-center justify-center bg-neutral-950 transition-opacity duration-500 ${
        leaving ? "opacity-0" : "opacity-100"
      }`}
    >
      <div className="rain-grid pointer-events-none absolute inset-0 opacity-60" />
      <div className="relative w-full max-w-md px-8 font-mono">
        <p className="mb-1 text-[10px] uppercase tracking-[0.4em] text-cyan-300/60">System</p>
        <h1 className="mb-6 text-3xl font-light tracking-[0.35em] text-cyan-100">RAIN</h1>

        <ul className="space-y-1.5 text-xs">
          {checks.slice(0, shown).map((check) => (
            <li key={check.label} className="rain-boot-line flex items-center justify-between gap-4">
              <span className="text-neutral-400">
                <span className="text-cyan-400/70">›</span> {check.label}
              </span>
              <span
                className={
                  check.ok === null
                    ? "text-neutral-500 animate-pulse"
                    : check.ok
                      ? "text-emerald-400"
                      : "text-amber-400/80"
                }
              >
                {check.ok === null ? "checking" : check.detail}
              </span>
            </li>
          ))}
        </ul>

        <div className="mt-6 h-px w-full overflow-hidden bg-neutral-800">
          <div
            className="h-full bg-cyan-400 transition-all duration-300"
            style={{ width: `${(Math.min(shown, checks.length) / Math.max(checks.length, 1)) * 100}%` }}
          />
        </div>
        <p className="mt-3 text-[10px] uppercase tracking-[0.3em] text-neutral-600">Click to skip</p>
      </div>
    </div>
  );
}
