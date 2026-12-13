"use client";

// "What Rain knows about you": every memory, where it came from, and the
// learned speaking style, with edit and delete for each.

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  deleteMemory,
  editMemory,
  getMemories,
  resetStyle,
  type MemoryPage,
  type StoredMemory,
} from "@/lib/api";

const SOURCE_LABEL: Record<string, string> = {
  conversation: "Learned in conversation",
  onboarding: "From setup",
  user: "You asked me to remember",
};

const KIND_LABEL: Record<string, string> = {
  about_user: "You",
  person: "People",
  preference: "Likes & dislikes",
  plan: "Plans & goals",
  how_to_respond: "How to talk to you",
};

function MemoryRow({ memory, onChanged }: { memory: StoredMemory; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(memory.text);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    await editMemory(memory.id, text.trim());
    setBusy(false);
    setEditing(false);
    onChanged();
  }

  async function remove() {
    setBusy(true);
    await deleteMemory(memory.id);
    onChanged();
  }

  return (
    <li className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-3">
      {editing ? (
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={2}
          className="w-full resize-none rounded-lg border border-neutral-700 bg-neutral-950 px-3 py-2 text-sm outline-none focus:border-cyan-500/60"
        />
      ) : (
        <p className="text-sm text-neutral-200">{memory.text}</p>
      )}
      <div className="mt-2 flex items-center justify-between gap-2 text-xs text-neutral-500">
        <span>
          {SOURCE_LABEL[memory.source] ?? memory.source}
          {memory.use_count > 0 && ` · recalled ${memory.use_count}×`}
        </span>
        <span className="flex gap-3">
          {editing ? (
            <>
              <button onClick={save} disabled={busy || text.trim().length < 3} className="text-cyan-300 disabled:opacity-40">
                Save
              </button>
              <button onClick={() => { setText(memory.text); setEditing(false); }} className="hover:text-neutral-200">
                Cancel
              </button>
            </>
          ) : (
            <>
              <button onClick={() => setEditing(true)} className="hover:text-neutral-200">Edit</button>
              <button onClick={remove} disabled={busy} className="hover:text-red-300">Forget</button>
            </>
          )}
        </span>
      </div>
    </li>
  );
}

export default function Memories() {
  const [page, setPage] = useState<MemoryPage | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    getMemories()
      .then(setPage)
      .catch(() => setError("Couldn't load memories. Are you signed in?"));
  }

  useEffect(load, []);

  const groups = page
    ? Object.keys(KIND_LABEL)
        .map((kind) => ({ kind, items: page.memories.filter((m) => m.kind === kind) }))
        .filter((g) => g.items.length > 0)
    : [];

  return (
    <main className="min-h-screen bg-neutral-950 px-6 py-10 text-neutral-100">
      <div className="mx-auto max-w-2xl">
        <div className="mb-8 flex items-center justify-between">
          <div>
            <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-300/70">Rain</p>
            <h1 className="text-2xl font-semibold">What I know about you</h1>
          </div>
          <Link href="/" className="text-sm text-neutral-400 hover:text-neutral-100">← Back</Link>
        </div>

        {error && <p className="text-sm text-red-400">{error}</p>}

        {page && (
          <>
            <section className="mb-8 rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
              <div className="mb-1 flex items-center justify-between">
                <h2 className="text-sm font-semibold">How you talk</h2>
                {page.style && (
                  <button
                    onClick={() => resetStyle().then(load)}
                    className="text-xs text-neutral-500 hover:text-red-300"
                  >
                    Reset
                  </button>
                )}
              </div>
              <p className="text-sm text-neutral-300">
                {page.style ?? "Not learned yet. I pick this up after a few conversations."}
              </p>
              {page.preferred_name && (
                <p className="mt-2 text-xs text-neutral-500">I call you {page.preferred_name}.</p>
              )}
            </section>

            {page.memories.length === 0 ? (
              <p className="text-sm text-neutral-400">
                Nothing yet.{" "}
                {!page.onboarding_done && (
                  <Link href="/onboarding" className="text-cyan-300 underline">Answer a few questions</Link>
                )}{" "}
                or just talk to me, and things worth remembering will show up here.
              </p>
            ) : (
              groups.map((group) => (
                <section key={group.kind} className="mb-6">
                  <h2 className="mb-2 font-mono text-xs uppercase tracking-[0.2em] text-neutral-500">
                    {KIND_LABEL[group.kind]} · {group.items.length}
                  </h2>
                  <ul className="space-y-2">
                    {group.items.map((m) => (
                      <MemoryRow key={m.id} memory={m} onChanged={load} />
                    ))}
                  </ul>
                </section>
              ))
            )}

            <p className="mt-10 text-xs text-neutral-600">
              {page.memories.length} memories ·{" "}
              <Link href="/onboarding" className="underline hover:text-neutral-300">
                {page.onboarding_done ? "Redo setup questions" : "Answer setup questions"}
              </Link>
            </p>
          </>
        )}
      </div>
    </main>
  );
}
