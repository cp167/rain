"use client";

// Onboarding: a few questions, one at a time, so Rain starts out knowing
// the basics instead of learning them over weeks. Every answer becomes a
// memory the user can later see, edit or delete on the Memory page.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getOnboardingQuestions, submitOnboarding, type OnboardingQuestion } from "@/lib/api";

export default function Onboarding() {
  const router = useRouter();
  const [questions, setQuestions] = useState<OnboardingQuestion[] | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [sample, setSample] = useState("");
  const [step, setStep] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getOnboardingQuestions()
      .then((r) => setQuestions(r.questions))
      .catch(() => setError("Couldn't load the questions. Are you signed in, and is the backend running?"));
  }, []);

  if (error && !questions) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-neutral-950 px-6 text-neutral-300">
        <div className="space-y-3 text-center">
          <p>{error}</p>
          <Link href="/" className="text-cyan-300 underline">Back to Rain</Link>
        </div>
      </main>
    );
  }
  if (!questions) {
    return <main className="min-h-screen bg-neutral-950" />;
  }

  // One extra step at the end for the writing sample.
  const total = questions.length + 1;
  const onSample = step === questions.length;
  const current = questions[step];

  async function finish() {
    setSaving(true);
    setError(null);
    try {
      await submitOnboarding(answers, sample);
      router.push("/");
    } catch {
      setError("Saving didn't work. Try again.");
      setSaving(false);
    }
  }

  function next() {
    if (step < total - 1) setStep(step + 1);
    else void finish();
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-neutral-950 px-6 text-neutral-100">
      <div className="w-full max-w-xl">
        <div className="mb-8 h-1 w-full overflow-hidden rounded-full bg-neutral-800">
          <div
            className="h-full bg-cyan-400 transition-all duration-300"
            style={{ width: `${((step + 1) / total) * 100}%` }}
          />
        </div>

        <p className="mb-2 font-mono text-xs uppercase tracking-[0.25em] text-cyan-300/70">
          Setting up Rain · {step + 1} of {total}
        </p>

        {onSample ? (
          <>
            <h1 className="mb-2 text-2xl font-semibold">Teach me how you talk</h1>
            <p className="mb-4 text-sm text-neutral-400">
              Optional. Paste a few messages you&apos;ve sent to friends, one per line. I&apos;ll
              learn your style from them, not what they&apos;re about, and I don&apos;t keep the
              messages themselves.
            </p>
            <textarea
              value={sample}
              onChange={(e) => setSample(e.target.value)}
              rows={8}
              placeholder={"haan yaar coming in 5\nlmao no way\nokk send me the notes"}
              className="w-full resize-none rounded-xl border border-neutral-800 bg-neutral-900 px-4 py-3 text-sm outline-none focus:border-cyan-500/60"
            />
          </>
        ) : (
          <>
            <h1 className="mb-4 text-2xl font-semibold">{current.question}</h1>
            <textarea
              key={current.key}
              autoFocus
              value={answers[current.key] ?? ""}
              onChange={(e) => setAnswers({ ...answers, [current.key]: e.target.value })}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  next();
                }
              }}
              rows={3}
              placeholder={current.placeholder}
              className="w-full resize-none rounded-xl border border-neutral-800 bg-neutral-900 px-4 py-3 text-sm outline-none focus:border-cyan-500/60"
            />
          </>
        )}

        {error && <p className="mt-3 text-sm text-red-400">{error}</p>}

        <div className="mt-6 flex items-center justify-between">
          <button
            onClick={() => setStep(Math.max(0, step - 1))}
            disabled={step === 0 || saving}
            className="text-sm text-neutral-500 hover:text-neutral-200 disabled:opacity-0"
          >
            Back
          </button>
          <div className="flex gap-2">
            {!onSample && (
              <button
                onClick={() => {
                  setAnswers({ ...answers, [current.key]: "" });
                  next();
                }}
                className="rounded-lg px-4 py-2 text-sm text-neutral-400 hover:text-neutral-100"
              >
                Skip
              </button>
            )}
            <button
              onClick={next}
              disabled={saving}
              className="rounded-lg bg-cyan-500 px-5 py-2 text-sm font-medium text-neutral-950 disabled:opacity-50"
            >
              {onSample ? (saving ? "Saving…" : "Finish") : "Next"}
            </button>
          </div>
        </div>
      </div>
    </main>
  );
}
