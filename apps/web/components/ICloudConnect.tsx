"use client";

// A small dialog for connecting (or disconnecting) iCloud Calendar.
//
// Apple has no "Sign in with Apple" for calendars, so this asks for the
// Apple ID and an app-specific password: a separate password Apple creates
// for one app, which can be revoked without changing the real one.

import { useState } from "react";
import { connectICloud, disconnectICloud } from "@/lib/api";

type Props = {
  connected: boolean;
  onClose: () => void;
  onChange: (connected: boolean) => void;
};

export default function ICloudConnect({ connected, onClose, onChange }: Props) {
  const [appleId, setAppleId] = useState("");
  const [password, setPassword] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [calendars, setCalendars] = useState<string[] | null>(null);

  async function handleConnect(e: React.FormEvent) {
    e.preventDefault();
    setWorking(true);
    setError(null);
    try {
      const names = await connectICloud(appleId, password);
      setCalendars(names);
      setPassword("");
      onChange(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't connect.");
    } finally {
      setWorking(false);
    }
  }

  async function handleDisconnect() {
    setWorking(true);
    await disconnectICloud();
    setWorking(false);
    onChange(false);
    onClose();
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 px-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-2xl border border-neutral-800 bg-neutral-950 p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="text-base font-semibold">iCloud Calendar</h2>

        {calendars ? (
          <>
            <p className="mt-3 text-sm text-neutral-300">
              Connected. Rain can now see{" "}
              {calendars.length === 0 ? "your iCloud calendars" : calendars.join(", ")}.
            </p>
            <button
              onClick={onClose}
              className="mt-5 rounded-lg bg-cyan-500 px-4 py-2 text-sm font-medium text-neutral-950"
            >
              Done
            </button>
          </>
        ) : connected ? (
          <>
            <p className="mt-3 text-sm text-neutral-300">
              iCloud Calendar is connected. Disconnecting deletes the saved password from Rain.
              To shut off access completely, also revoke the app-specific password at
              account.apple.com.
            </p>
            <div className="mt-5 flex gap-2">
              <button
                onClick={handleDisconnect}
                disabled={working}
                className="rounded-lg border border-red-500/50 px-4 py-2 text-sm text-red-300 hover:bg-red-500/10 disabled:opacity-50"
              >
                Disconnect
              </button>
              <button onClick={onClose} className="rounded-lg px-4 py-2 text-sm text-neutral-400">
                Cancel
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={handleConnect} className="mt-3 space-y-3">
            <ol className="list-decimal space-y-1 pl-5 text-xs text-neutral-400">
              <li>
                Go to{" "}
                <a
                  href="https://account.apple.com"
                  target="_blank"
                  rel="noreferrer"
                  className="text-cyan-300 underline"
                >
                  account.apple.com
                </a>{" "}
                and sign in.
              </li>
              <li>Open Sign-In and Security, then App-Specific Passwords.</li>
              <li>Create one called &quot;Rain&quot; and paste it below.</li>
            </ol>

            <input
              type="email"
              required
              autoComplete="username"
              placeholder="Apple ID email"
              value={appleId}
              onChange={(e) => setAppleId(e.target.value)}
              className="w-full rounded-lg border border-neutral-800 bg-neutral-900 px-3 py-2 text-sm outline-none focus:border-cyan-500/60"
            />
            <input
              type="password"
              required
              autoComplete="off"
              placeholder="App-specific password (xxxx-xxxx-xxxx-xxxx)"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-lg border border-neutral-800 bg-neutral-900 px-3 py-2 text-sm outline-none focus:border-cyan-500/60"
            />

            {error && <p className="text-sm text-red-400">{error}</p>}

            <p className="text-xs text-neutral-500">
              The password is stored encrypted. It also works for iCloud mail and contacts, but
              Rain only ever uses it for your calendar.
            </p>

            <div className="flex gap-2">
              <button
                type="submit"
                disabled={working}
                className="rounded-lg bg-cyan-500 px-4 py-2 text-sm font-medium text-neutral-950 disabled:opacity-50"
              >
                {working ? "Checking…" : "Connect"}
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg px-4 py-2 text-sm text-neutral-400"
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
