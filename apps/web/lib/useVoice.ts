"use client";

// Voice in and voice out.
//
//   Listening (speech -> text): microphone audio is streamed to the
//   backend's /stt WebSocket, which relays it to Deepgram and sends back
//   transcripts as the user speaks.
//
//   Speaking (text -> speech): each sentence is sent to the backend's /tts
//   endpoint, which returns natural-sounding audio. If the backend has no
//   voice key, the browser's built-in voice is used instead.
//
// The microphone stays on while Rain talks, so the user can interrupt just
// by speaking ("barge-in").

import { useCallback, useEffect, useRef, useState } from "react";
import { API_URL, STT_URL } from "./api";
import { AudioEngine } from "./audio";
import type { ServerEvent } from "./events";

const SPEECH_LANG = "en-IN";

// How long to keep listening with nothing said before switching voice off.
const SILENCE_TIMEOUT_MS = 8000;

// After waking by the wake phrase, the user has this long to start talking.
// If they don't, Rain goes back to sleep without answering anything, so a
// false wake can't turn into Rain replying to the room.
const WAKE_WINDOW_MS = 4000;

// How many words must be heard while Rain is talking before it counts as
// an interruption. One stray word is more likely a cough or leftover echo.
const BARGE_IN_MIN_WORDS = 2;

// One audio engine for the page. Creating it does nothing until it is used.
const engine = new AudioEngine();

// Messages the /stt WebSocket sends back.
type SttMessage =
  | { type: "ready" }
  | { type: "transcript"; text: string; final: boolean; speech_final: boolean }
  | { type: "utterance_end" }
  | { type: "error"; message: string };

// Pull complete sentences off the front of `buffer`. A sentence ends at
// . ! or ? followed by a space, so "3.5 degrees" isn't cut in half.
// Returns the sentences and whatever incomplete text is left over.
export function takeSentences(buffer: string): { sentences: string[]; rest: string } {
  const sentences: string[] = [];
  const boundary = /[.!?]+["')\]]*\s+/g;
  let start = 0;
  let match: RegExpExecArray | null;
  while ((match = boundary.exec(buffer)) !== null) {
    const sentence = buffer.slice(start, match.index + match[0].length).trim();
    if (sentence) sentences.push(sentence);
    start = match.index + match[0].length;
  }
  return { sentences, rest: buffer.slice(start) };
}

// Remove characters that sound wrong when read aloud.
function cleanForSpeech(text: string): string {
  return text.replace(/[*_#`]/g, "").trim();
}

function words(text: string): string[] {
  return text.toLowerCase().replace(/[^a-z0-9\s']/g, " ").split(/\s+/).filter(Boolean);
}

// Is what the microphone heard just Rain's own voice leaking through?
// Echo cancellation removes most of it, but not always all. If most of the
// heard words are words Rain is saying right now, treat it as echo.
export function isEcho(heard: string, rainIsSaying: string): boolean {
  const heardWords = words(heard);
  if (heardWords.length === 0) return true;
  const spoken = new Set(words(rainIsSaying));
  const matches = heardWords.filter((word) => spoken.has(word)).length;
  return matches / heardWords.length >= 0.6;
}

type Options = {
  // A turn is being generated.
  busy: boolean;
  // Called with what the user said, once they finish speaking.
  onTranscript: (text: string) => void;
  // Called when the user talks over Rain, to cancel the turn in progress.
  onInterrupt: () => void;
};

export function useVoice({ busy, onTranscript, onInterrupt }: Options) {
  const [supported, setSupported] = useState(false);
  const [voiceOn, setVoiceOn] = useState(false); // the user's on/off switch
  const [connected, setConnected] = useState(false); // speech recognition is live
  const [speaking, setSpeaking] = useState(false); // Rain's voice is playing
  const [interim, setInterim] = useState(""); // words heard so far
  const [voiceError, setVoiceError] = useState<string | null>(null);
  // The part of Rain's reply that has been spoken so far. The voice view
  // shows this instead of the raw text, so words appear as they are heard.
  const [spokenText, setSpokenText] = useState("");

  // Refs hold the latest values for code that runs outside React's render
  // cycle (socket callbacks, timers, the audio queue).
  const onTranscriptRef = useRef(onTranscript);
  const onInterruptRef = useRef(onInterrupt);
  const voiceOnRef = useRef(false);
  const busyRef = useRef(busy);
  const speakingRef = useRef(false);
  const connectedRef = useRef(false);

  // --- speaking ---
  // Text received but not yet spoken, waiting for the end of its sentence.
  const bufferRef = useRef("");
  // How many sentences are queued or playing.
  const pendingRef = useRef(0);
  // Goes up every time speech is stopped. Sentences queued before the stop
  // carry the old number, so their late callbacks are ignored.
  const generationRef = useRef(0);
  // Sentences play one after another by chaining onto this promise.
  const queueRef = useRef<Promise<void>>(Promise.resolve());
  // Whether the backend can produce speech. Assumed yes until it says no.
  const serverVoiceRef = useRef(true);
  const usingBrowserVoiceRef = useRef(false);
  // True between turns, so the first text of a new reply clears the old one.
  const newTurnRef = useRef(true);
  // Everything Rain is saying in this reply, for telling echo from the user.
  const rainSayingRef = useRef("");

  // --- listening ---
  // Finished pieces of what the user is currently saying.
  const heardPartsRef = useRef<string[]>([]);
  // A finished utterance waiting for the current turn to be cancelled.
  const waitingTranscriptRef = useRef<string | null>(null);
  const silenceTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // True from a wake-phrase start until the user's first full sentence.
  const wakeWindowRef = useRef(false);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
    onInterruptRef.current = onInterrupt;
  }, [onTranscript, onInterrupt]);

  useEffect(() => {
    voiceOnRef.current = voiceOn;
    busyRef.current = busy;
    speakingRef.current = speaking;
    connectedRef.current = connected;
  }, [voiceOn, busy, speaking, connected]);

  useEffect(() => {
    setSupported(
      typeof MediaRecorder !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia),
    );
  }, []);

  // ---- Speaking ---------------------------------------------------------------

  // Ask the backend for natural-sounding audio of one sentence.
  const fetchSpeech = useCallback(async (text: string): Promise<AudioBuffer | null> => {
    if (!serverVoiceRef.current) return null;
    const response = await fetch(`${API_URL}/tts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({ text }),
    });
    if (response.status === 503) {
      // No voice key on the server: stop asking, use the browser's voice.
      serverVoiceRef.current = false;
      return null;
    }
    if (!response.ok) return null;
    return engine.decode(await response.arrayBuffer());
  }, []);

  // The fallback: the browser's built-in voice.
  const browserSpeak = useCallback((text: string): Promise<void> => {
    return new Promise((resolve) => {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = SPEECH_LANG;
      utterance.rate = 1.05;
      utterance.onend = () => resolve();
      utterance.onerror = () => resolve();
      window.speechSynthesis.speak(utterance);
    });
  }, []);

  const speak = useCallback(
    (text: string) => {
      const cleaned = cleanForSpeech(text);
      if (!cleaned) return;

      const generation = generationRef.current;
      const stale = () => generation !== generationRef.current;

      pendingRef.current += 1;
      speakingRef.current = true;
      setSpeaking(true);
      rainSayingRef.current += ` ${cleaned}`;

      // Start downloading this sentence's audio right away, even while an
      // earlier sentence is still playing, so there is no gap between them.
      const audio = fetchSpeech(cleaned).catch(() => null);

      // Each sentence waits for the one before it, so they play in order.
      queueRef.current = queueRef.current
        .then(async () => {
          if (stale()) return;
          const buffer = await audio;
          if (stale()) return;
          usingBrowserVoiceRef.current = buffer === null;
          // Reveal this sentence's text at the moment its audio starts.
          setSpokenText((shown) => (shown ? `${shown} ${cleaned}` : cleaned));
          if (buffer) await engine.play(buffer);
          else await browserSpeak(cleaned);
        })
        .catch(() => undefined)
        .then(() => {
          if (stale()) return;
          pendingRef.current = Math.max(0, pendingRef.current - 1);
          if (pendingRef.current === 0) {
            speakingRef.current = false;
            setSpeaking(false);
          }
        });
    },
    [fetchSpeech, browserSpeak],
  );

  const stopSpeaking = useCallback(() => {
    generationRef.current += 1;
    pendingRef.current = 0;
    bufferRef.current = "";
    queueRef.current = Promise.resolve();
    engine.stop();
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    speakingRef.current = false;
    setSpeaking(false);
  }, []);

  // Feed every server event in here. Text is spoken sentence by sentence as
  // it streams, so Rain starts talking before the full reply has arrived.
  const handleEvent = useCallback(
    (event: ServerEvent) => {
      if (!voiceOnRef.current) return;

      if (event.type === "token") {
        if (newTurnRef.current) {
          newTurnRef.current = false;
          rainSayingRef.current = "";
          setSpokenText("");
        }
        const { sentences, rest } = takeSentences(bufferRef.current + event.text);
        bufferRef.current = rest;
        sentences.forEach(speak);
      } else if (event.type === "done") {
        // Speak whatever is left that never reached a full stop.
        const rest = bufferRef.current;
        bufferRef.current = "";
        speak(rest);
        newTurnRef.current = true;
      }
    },
    [speak],
  );

  // ---- Listening --------------------------------------------------------------

  const turnVoiceOff = useCallback(() => {
    stopSpeaking();
    engine.stopMic();
    // Update the ref straight away, so socket callbacks that fire before the
    // next render already see that voice is off.
    voiceOnRef.current = false;
    wakeWindowRef.current = false;
    setVoiceOn(false);
  }, [stopSpeaking]);

  // Hand a finished utterance to the chat. If a turn is still being
  // cancelled, hold it until the chat is free (see the effect below).
  const deliver = useCallback((text: string) => {
    wakeWindowRef.current = false; // the user has spoken: normal timing from now
    if (busyRef.current) waitingTranscriptRef.current = text;
    else onTranscriptRef.current(text);
  }, []);

  useEffect(() => {
    if (!busy && waitingTranscriptRef.current) {
      const text = waitingTranscriptRef.current;
      waitingTranscriptRef.current = null;
      onTranscriptRef.current(text);
    }
  }, [busy]);

  // While voice is on: keep one connection to /stt open and stream the
  // microphone into it.
  useEffect(() => {
    if (!voiceOn) return;
    const stream = engine.stream;
    if (!stream) return;

    const socket = new WebSocket(STT_URL);
    let recorder: MediaRecorder | null = null;
    heardPartsRef.current = [];

    function finishUtterance() {
      const text = heardPartsRef.current.join(" ").trim();
      heardPartsRef.current = [];
      setInterim("");
      if (text) deliver(text);
    }

    function handleTranscript(text: string, final: boolean, speechFinal: boolean) {
      if (text) {
        const rainActive = speakingRef.current || busyRef.current;

        if (rainActive) {
          // Rain is talking or working. Is this the user, or Rain's echo?
          if (isEcho(text, rainSayingRef.current)) return;

          const soFar = [...heardPartsRef.current, text].join(" ");
          if (words(soFar).length < BARGE_IN_MIN_WORDS) return;

          // The user is talking over Rain: stop it and listen to them.
          stopSpeaking();
          onInterruptRef.current();
        }

        if (final) heardPartsRef.current.push(text);
        setInterim([...heardPartsRef.current, final ? "" : text].join(" ").trim());
      }
      if (speechFinal) finishUtterance();
    }

    socket.onmessage = (message) => {
      let data: SttMessage;
      try {
        data = JSON.parse(message.data) as SttMessage;
      } catch {
        return;
      }

      if (data.type === "ready") {
        // The relay is connected to Deepgram: start sending audio, in small
        // pieces four times a second.
        const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
          ? "audio/webm;codecs=opus"
          : undefined;
        recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
        recorder.ondataavailable = (event) => {
          if (event.data.size > 0 && socket.readyState === WebSocket.OPEN) {
            socket.send(event.data);
          }
        };
        recorder.start(250);
        setConnected(true);
      } else if (data.type === "transcript") {
        handleTranscript(data.text, data.final, data.speech_final);
      } else if (data.type === "utterance_end") {
        finishUtterance();
      } else if (data.type === "error") {
        setVoiceError(data.message);
        turnVoiceOff();
      }
    };

    socket.onclose = () => {
      setConnected(false);
      // If the connection drops while voice is meant to be on, say so
      // instead of leaving the orb looking like it is listening.
      if (voiceOnRef.current) {
        setVoiceError("Lost the connection to speech recognition. Tap the orb to try again.");
        turnVoiceOff();
      }
    };

    return () => {
      socket.onclose = null;
      socket.onmessage = null;
      if (recorder && recorder.state !== "inactive") recorder.stop();
      socket.close();
      setConnected(false);
      setInterim("");
    };
  }, [voiceOn, deliver, stopSpeaking, turnVoiceOff]);

  // Rain is waiting for the user: voice on, recognition live, and Rain
  // neither working nor talking.
  const listening = voiceOn && connected && !busy && !speaking;

  // If nothing is said for a while, switch voice off instead of leaving
  // the microphone open. Hearing anything restarts the countdown.
  //
  // Right after a wake-phrase start, the window is shorter and only words
  // the user has started saying (interim text) hold it open.
  useEffect(() => {
    clearTimeout(silenceTimerRef.current);
    if (!listening) return;
    const delay = wakeWindowRef.current && !interim ? WAKE_WINDOW_MS : SILENCE_TIMEOUT_MS;
    silenceTimerRef.current = setTimeout(() => {
      wakeWindowRef.current = false;
      engine.chime("sleep"); // so going back to sleep is never silent
      turnVoiceOff();
    }, delay);
    return () => clearTimeout(silenceTimerRef.current);
  }, [listening, interim, turnVoiceOff]);

  const toggleVoice = useCallback(async () => {
    setVoiceError(null);
    if (voiceOnRef.current) {
      turnVoiceOff();
      return;
    }
    // This runs inside a click, which is what lets the browser start audio.
    engine.unlock();
    try {
      await engine.startMic();
    } catch {
      setVoiceError("Microphone access was blocked. Allow it in the browser's site settings.");
      return;
    }
    setSpokenText("");
    setVoiceOn(true);
  }, [turnVoiceOff]);

  // Start a conversation because the wake phrase was heard (rather than a
  // tap). The chime says "I'm listening" out loud, so Rain never wakes
  // without the user knowing, and it is the cue to start talking.
  const startFromWake = useCallback(async () => {
    if (voiceOnRef.current) return;
    engine.unlock();
    engine.chime("wake");
    wakeWindowRef.current = true;
    await toggleVoice();
  }, [toggleVoice]);

  // Release the microphone if the page is closed with voice still on.
  useEffect(() => {
    return () => engine.stopMic();
  }, []);

  // How loud the sound is right now, 0 to 1. The orb reads this every frame:
  // Rain's voice while speaking, the microphone while listening.
  const getLevel = useCallback((): number => {
    if (speakingRef.current) {
      // The browser's built-in voice can't be measured, so pulse gently.
      if (usingBrowserVoiceRef.current) return 0.35 + 0.25 * Math.sin(performance.now() / 110);
      return engine.outputLevel();
    }
    if (voiceOnRef.current && connectedRef.current && !busyRef.current) return engine.micLevel();
    return 0;
  }, []);

  return {
    supported,
    voiceOn,
    listening,
    speaking,
    interim,
    spokenText,
    voiceError,
    toggleVoice,
    startFromWake,
    stopSpeaking,
    handleEvent,
    getLevel,
  };
}
