"use client";

// Listens for the wake phrase while Rain is otherwise idle, in two stages.
//
//   Stage 1 (here, on the device): the models in wakeWord.ts score every
//   80 ms of microphone audio. Nothing leaves the device at this stage.
//
//   Stage 2 (the backend's /wake/verify): when stage 1 fires, the last
//   ~2.4 seconds of audio is sent once to be transcribed. Rain wakes only
//   if the transcript really contains "rain". This throws out the false
//   alarms stage 1 makes on TV, music and other people's conversation.

import { useEffect, useRef, useState } from "react";
import { WAKE_VERIFY_URL } from "./api";
import { FRAME_SAMPLES, SAMPLE_RATE, WakeWordDetector, type OrtLike } from "./wakeWord";

// ONNX Runtime is loaded from a CDN as a plain script, which defines a
// global `ort`. This sidesteps bundler setup for its WebAssembly files.
const ORT_SCRIPT = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/ort.min.js";

const MODELS_PATH = "/models";

// The wake word models to try, in order. hey_rain.onnx is the custom one;
// until it has been trained and added, the stock "Hey Jarvis" model is used.
const WAKE_MODELS = [
  { file: "hey_rain.onnx", phrase: "Hey Rain" },
  { file: "hey_jarvis.onnx", phrase: "Hey Jarvis" },
];

// Score (0 to 1) above which the phrase counts as heard. Higher means fewer
// false alarms but more misses. The trained model scores the user's voice
// around 0.2, so the bar sits just below that. Can be overridden for
// testing by opening the page with ?threshold=0.12 (for example).
const DEFAULT_THRESHOLD = 0.15;

function readThreshold(): number {
  if (typeof window === "undefined") return DEFAULT_THRESHOLD;
  const value = Number(new URLSearchParams(window.location.search).get("threshold"));
  return value > 0 && value < 1 ? value : DEFAULT_THRESHOLD;
}

type OrtGlobal = OrtLike & { env: { wasm: { numThreads: number; wasmPaths: string } } };

let ortPromise: Promise<OrtGlobal> | null = null;

function loadOrt(): Promise<OrtGlobal> {
  ortPromise ??= new Promise((resolve, reject) => {
    const existing = (window as unknown as { ort?: OrtGlobal }).ort;
    if (existing) return resolve(existing);

    const script = document.createElement("script");
    script.src = ORT_SCRIPT;
    script.onload = () => {
      const ort = (window as unknown as { ort?: OrtGlobal }).ort;
      if (!ort) return reject(new Error("ONNX Runtime did not load"));
      // One thread is plenty for models this small, and more would need
      // special security headers on the page.
      ort.env.wasm.numThreads = 1;
      // Fetch the WebAssembly files from the same place as the script.
      ort.env.wasm.wasmPaths = ORT_SCRIPT.slice(0, ORT_SCRIPT.lastIndexOf("/") + 1);
      resolve(ort);
    };
    script.onerror = () => reject(new Error("Could not download ONNX Runtime"));
    document.head.appendChild(script);
  });
  return ortPromise;
}

async function fetchModel(file: string): Promise<ArrayBuffer | null> {
  const response = await fetch(`${MODELS_PATH}/${file}`);
  // A missing file can come back as an HTML "not found" page, so check the
  // type as well as the status.
  const type = response.headers.get("content-type") ?? "";
  if (!response.ok || type.includes("text/html")) return null;
  return response.arrayBuffer();
}

let detectorPromise: Promise<{ detector: WakeWordDetector; phrase: string }> | null = null;

// Download and prepare the models once, then reuse them.
function loadDetector() {
  detectorPromise ??= (async () => {
    const ort = await loadOrt();
    const [melspectrogram, embedding] = await Promise.all([
      fetchModel("melspectrogram.onnx"),
      fetchModel("embedding_model.onnx"),
    ]);
    if (!melspectrogram || !embedding) throw new Error("Wake word models are missing");

    for (const candidate of WAKE_MODELS) {
      const wakeWord = await fetchModel(candidate.file);
      if (!wakeWord) continue;
      const detector = await WakeWordDetector.load(ort, { melspectrogram, embedding, wakeWord });
      return { detector, phrase: candidate.phrase };
    }
    throw new Error("No wake word model found");
  })();
  // If loading failed, allow another attempt next time.
  detectorPromise.catch(() => {
    detectorPromise = null;
  });
  return detectorPromise;
}

type Options = {
  // Listen for the phrase right now?
  enabled: boolean;
  // Called once each time the phrase is heard and confirmed.
  onWake: () => void;
};

// Pieces of audio waiting to be analysed. If analysis falls this far behind
// (2 seconds), the backlog is thrown away and the detector starts fresh,
// rather than reacting to something said long ago.
const MAX_BACKLOG = 25;

// How much recent audio to keep for the stage 2 check: 30 pieces of 80 ms.
const HISTORY_FRAMES = 30;

// After stage 1 fires, keep recording this many more pieces (320 ms) before
// sending, so the end of the word "rain" is in the clip.
const TRAILING_FRAMES = 4;

// After a rejected check, ignore stage 1 briefly, so one long stretch of TV
// audio doesn't send a stream of checks.
const REJECT_COOLDOWN_MS = 1500;

// After a confirmed wake, ignore the phrase so it can't trigger twice.
const WAKE_COOLDOWN_MS = 2000;

export type WakeStats = {
  fired: number; // times stage 1 thought it heard the phrase
  woke: number; // times stage 2 confirmed it
  rejected: number; // times stage 2 threw it out
  lastHeard: string | null; // what stage 2 transcribed last time
};

// Package raw audio as a WAV file: a 44-byte header describing the format
// (16 kHz, 16-bit, mono), followed by the samples.
function toWav(samples: Float32Array): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const text = (offset: number, value: string) =>
    [...value].forEach((char, i) => view.setUint8(offset + i, char.charCodeAt(0)));

  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true); // size of this section
  view.setUint16(20, 1, true); // plain PCM, no compression
  view.setUint16(22, 1, true); // one channel
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true); // bytes per second
  view.setUint16(32, 2, true); // bytes per sample
  view.setUint16(34, 16, true); // bits per sample
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);

  samples.forEach((sample, i) => {
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(44 + i * 2, clamped * 32767, true);
  });
  return new Blob([buffer], { type: "audio/wav" });
}

// Stage 2: ask the backend whether the clip really contains "rain".
// Any failure counts as "no": a missed wake is an annoyance, a false one is
// Rain answering a conversation it wasn't part of.
async function confirmWake(samples: Float32Array): Promise<{ wake: boolean; heard: string }> {
  try {
    const response = await fetch(WAKE_VERIFY_URL, {
      method: "POST",
      headers: { "Content-Type": "audio/wav" },
      credentials: "include",
      body: toWav(samples),
    });
    if (!response.ok) return { wake: false, heard: `(check failed: ${response.status})` };
    return await response.json();
  } catch {
    return { wake: false, heard: "(check failed: no connection)" };
  }
}

export function useWakeWord({ enabled, onWake }: Options) {
  const [ready, setReady] = useState(false); // actively listening for the phrase
  const [phrase, setPhrase] = useState("Hey Rain");
  const [wakeError, setWakeError] = useState<string | null>(null);
  // True when the browser won't start audio until the user clicks or presses
  // a key somewhere on the page (its autoplay rule).
  const [needsGesture, setNeedsGesture] = useState(false);
  // True while a stage 2 check is in flight.
  const [checking, setChecking] = useState(false);
  const [threshold, setThreshold] = useState(DEFAULT_THRESHOLD);
  const thresholdRef = useRef(DEFAULT_THRESHOLD);

  // Counts for the debug readout, kept across start/stop.
  const statsRef = useRef<WakeStats>({ fired: 0, woke: 0, rejected: 0, lastHeard: null });

  useEffect(() => {
    const value = readThreshold();
    thresholdRef.current = value;
    setThreshold(value);
  }, []);

  // The highest score in the last second and a half, for the debug readout.
  const peakRef = useRef(0);
  const peakAtRef = useRef(0);

  const onWakeRef = useRef(onWake);
  useEffect(() => {
    onWakeRef.current = onWake;
  }, [onWake]);

  useEffect(() => {
    if (!enabled) return;

    let cancelled = false;
    let stream: MediaStream | null = null;
    let context: AudioContext | null = null;
    let removeGestureListener = () => {};

    async function start() {
      try {
        const { detector, phrase: loadedPhrase } = await loadDetector();
        if (cancelled) return;
        detector.reset();
        setPhrase(loadedPhrase);

        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            // Rain is silent while waiting for the phrase, so there is no
            // echo to remove. Noise suppression is off because it can clip
            // the start of words; automatic gain keeps quiet voices usable.
            echoCancellation: false,
            noiseSuppression: false,
            autoGainControl: true,
          },
        });
        if (cancelled) return stream.getTracks().forEach((track) => track.stop());

        // Asking for a 16 kHz context makes the browser convert the
        // microphone's audio to the rate the models expect.
        context = new AudioContext({ sampleRate: SAMPLE_RATE });
        await context.audioWorklet.addModule("/wake-worklet.js");
        if (cancelled) return;

        const source = context.createMediaStreamSource(stream);
        const capture = new AudioWorkletNode(context, "wake-word-capture");
        source.connect(capture);

        // Browsers keep audio paused until the user has interacted with the
        // page. If that's the case, wait for the first click or key press.
        if (context.state === "suspended") {
          setNeedsGesture(true);
          const resume = () => {
            void context?.resume().then(() => setNeedsGesture(false));
            removeGestureListener();
          };
          window.addEventListener("pointerdown", resume);
          window.addEventListener("keydown", resume);
          removeGestureListener = () => {
            window.removeEventListener("pointerdown", resume);
            window.removeEventListener("keydown", resume);
          };
        }

        // Every piece must be analysed in order: each one continues the
        // sound of the one before. So pieces wait in a queue instead of
        // being skipped when the detector is busy.
        const queue: Float32Array[] = [];
        // The most recent audio, kept for the stage 2 check.
        const history: Float32Array[] = [];
        let working = false;
        let ignoreUntil = 0;
        // Pieces still to record after stage 1 fires; -1 when not waiting.
        let trailing = -1;
        let checkInFlight = false;

        async function runCheck() {
          checkInFlight = true;
          setChecking(true);

          const clip = new Float32Array(history.length * FRAME_SAMPLES);
          history.forEach((frame, i) => clip.set(frame, i * FRAME_SAMPLES));
          const result = await confirmWake(clip);

          const stats = statsRef.current;
          stats.lastHeard = result.heard || "(nothing)";
          checkInFlight = false;
          setChecking(false);
          if (cancelled) return;

          if (result.wake) {
            stats.woke += 1;
            ignoreUntil = performance.now() + WAKE_COOLDOWN_MS;
            onWakeRef.current();
          } else {
            stats.rejected += 1;
            ignoreUntil = performance.now() + REJECT_COOLDOWN_MS;
          }
          detector.reset();
        }

        async function drain() {
          if (working) return;
          working = true;
          try {
            while (queue.length > 0 && !cancelled) {
              const frame = queue.shift()!;

              history.push(frame);
              if (history.length > HISTORY_FRAMES) history.shift();

              // Stage 1 fired a moment ago: finish recording, then check.
              if (trailing >= 0) {
                trailing -= 1;
                if (trailing < 0) void runCheck();
                continue;
              }
              // While a check runs, keep recording but don't score.
              if (checkInFlight) continue;

              const score = await detector.process(frame);

              const now = performance.now();
              if (score >= peakRef.current || now - peakAtRef.current > 1500) {
                peakRef.current = score;
                peakAtRef.current = now;
              }

              if (score >= thresholdRef.current && now >= ignoreUntil && !cancelled) {
                statsRef.current.fired += 1;
                trailing = TRAILING_FRAMES;
              }
            }
          } catch (error) {
            console.error("Wake word detection failed:", error);
          } finally {
            working = false;
          }
        }

        capture.port.onmessage = (event: MessageEvent<Float32Array>) => {
          if (cancelled) return;
          queue.push(event.data);
          if (queue.length > MAX_BACKLOG) {
            queue.length = 0;
            detector.reset();
          }
          void drain();
        };

        setReady(true);
      } catch (error) {
        if (cancelled) return;
        console.error("Wake word could not start:", error);
        setWakeError("Wake word isn't available. Tap the orb to talk instead.");
      }
    }

    void start();

    return () => {
      cancelled = true;
      removeGestureListener();
      setReady(false);
      setNeedsGesture(false);
      setChecking(false);
      peakRef.current = 0;
      stream?.getTracks().forEach((track) => track.stop());
      void context?.close();
    };
  }, [enabled]);

  // The recent peak score, 0 to 1, for the debug readout.
  const getPeakScore = () =>
    performance.now() - peakAtRef.current > 1500 ? 0 : peakRef.current;

  const getStats = (): WakeStats => ({ ...statsRef.current });

  return { ready, phrase, wakeError, needsGesture, checking, threshold, getPeakScore, getStats };
}
