"use client";

// Voice in and voice out.
//
//   Listening (speech -> text): the browser's Web Speech API. Chrome and
//   Edge send the microphone audio to a speech service and return text.
//
//   Speaking (text -> speech): each sentence is sent to the backend's /tts
//   endpoint, which returns natural-sounding audio. If the backend has no
//   voice key, the browser's built-in voice is used instead.

import { useCallback, useEffect, useRef, useState } from "react";
import { API_URL } from "./api";
import { AudioEngine } from "./audio";
import type { ServerEvent } from "./events";

// TypeScript doesn't ship types for speech recognition, so describe the
// small part of it used here.
type RecognitionResult = { isFinal: boolean; 0: { transcript: string } };
type RecognitionEvent = { resultIndex: number; results: ArrayLike<RecognitionResult> };
type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: RecognitionEvent) => void) | null;
  onend: (() => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  start: () => void;
  abort: () => void;
};
type RecognitionClass = new () => Recognition;

function getRecognitionClass(): RecognitionClass | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: RecognitionClass;
    webkitSpeechRecognition?: RecognitionClass;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

const SPEECH_LANG = "en-IN";

// How long to keep listening with nothing said before switching voice off.
const SILENCE_TIMEOUT_MS = 8000;

// One audio engine for the page. Creating it does nothing until it is used.
const engine = new AudioEngine();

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

type Options = {
  // A turn is being generated, so don't listen yet.
  busy: boolean;
  // Called with what the user said, once they finish a sentence.
  onTranscript: (text: string) => void;
};

export function useVoice({ busy, onTranscript }: Options) {
  const [supported, setSupported] = useState(false);
  const [voiceOn, setVoiceOn] = useState(false); // the user's on/off switch
  const [listening, setListening] = useState(false); // mic is live right now
  const [speaking, setSpeaking] = useState(false); // Rain's voice is playing
  const [interim, setInterim] = useState(""); // words heard so far
  const [voiceError, setVoiceError] = useState<string | null>(null);
  // The part of Rain's reply that has been spoken so far. The voice view
  // shows this instead of the raw text, so words appear as they are heard.
  const [spokenText, setSpokenText] = useState("");
  // True between turns, so the first text of a new reply clears the old one.
  const newTurnRef = useRef(true);
  const silenceTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const recognitionRef = useRef<Recognition | null>(null);
  const wantListeningRef = useRef(false);
  const onTranscriptRef = useRef(onTranscript);
  const voiceOnRef = useRef(false);

  // Text received but not yet spoken, waiting for the end of its sentence.
  const bufferRef = useRef("");
  // How many sentences are queued or playing.
  const pendingRef = useRef(0);
  // Goes up every time speech is stopped. Sentences queued before the stop
  // carry the old number, so their late "finished" callbacks are ignored.
  const generationRef = useRef(0);
  // Sentences play one after another by chaining onto this promise.
  const queueRef = useRef<Promise<void>>(Promise.resolve());
  // Whether the backend can produce speech. Assumed yes until it says no.
  const serverVoiceRef = useRef(true);
  const usingBrowserVoiceRef = useRef(false);
  const speakingRef = useRef(false);
  const listeningRef = useRef(false);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

  useEffect(() => {
    voiceOnRef.current = voiceOn;
  }, [voiceOn]);

  useEffect(() => {
    setSupported(getRecognitionClass() !== null && "speechSynthesis" in window);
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
      setSpeaking(true);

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
          if (pendingRef.current === 0) setSpeaking(false);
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

  // Listen only when voice is on and Rain is neither working nor talking.
  // Not listening while Rain talks stops it from hearing its own voice
  // through the speakers and answering itself.
  const wantListening = voiceOn && !busy && !speaking;

  useEffect(() => {
    wantListeningRef.current = wantListening;
    const RecognitionImpl = getRecognitionClass();
    if (!RecognitionImpl) return;

    if (!wantListening) {
      clearTimeout(silenceTimerRef.current);
      recognitionRef.current?.abort();
      recognitionRef.current = null;
      setListening(false);
      setInterim("");
      return;
    }

    // If nothing is heard for a while, switch voice off instead of
    // leaving the microphone open. Any speech restarts the countdown.
    function resetSilenceTimer() {
      clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = setTimeout(() => {
        engine.stopMic();
        setVoiceOn(false);
      }, SILENCE_TIMEOUT_MS);
    }
    resetSilenceTimer();

    function start() {
      if (!RecognitionImpl || !wantListeningRef.current) return;

      const recognition = new RecognitionImpl();
      recognition.lang = SPEECH_LANG;
      recognition.continuous = false; // one utterance, then it ends
      recognition.interimResults = true; // show words as they're heard

      recognition.onresult = (event) => {
        resetSilenceTimer();
        let finalText = "";
        let partial = "";
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const result = event.results[i];
          if (result.isFinal) finalText += result[0].transcript;
          else partial += result[0].transcript;
        }
        setInterim(partial);
        if (finalText.trim()) {
          setInterim("");
          onTranscriptRef.current(finalText.trim());
        }
      };

      recognition.onerror = (event) => {
        if (event.error === "not-allowed" || event.error === "service-not-allowed") {
          setVoiceError("Microphone access was blocked. Allow it in the browser's site settings.");
          setVoiceOn(false);
        } else if (event.error === "audio-capture") {
          setVoiceError("No microphone was found.");
          setVoiceOn(false);
        }
        // "no-speech" and "aborted" are normal; onend restarts if needed.
      };

      recognition.onend = () => {
        if (recognitionRef.current !== recognition) return; // replaced already
        recognitionRef.current = null;
        setListening(false);
        // The browser stops after each utterance or a few seconds of
        // silence. If we still want to listen, start again.
        if (wantListeningRef.current) setTimeout(start, 250);
      };

      try {
        recognition.start();
        recognitionRef.current = recognition;
        setListening(true);
      } catch {
        // start() throws if a previous session hasn't fully closed yet.
        setTimeout(start, 400);
      }
    }

    start();

    return () => {
      clearTimeout(silenceTimerRef.current);
      wantListeningRef.current = false;
      recognitionRef.current?.abort();
      recognitionRef.current = null;
    };
  }, [wantListening]);

  const toggleVoice = useCallback(() => {
    setVoiceError(null);
    if (voiceOnRef.current) {
      stopSpeaking();
      engine.stopMic();
      setVoiceOn(false);
    } else {
      // This runs inside a click, which is what lets the browser start audio.
      engine.unlock();
      // The mic level only drives the orb, so failing here isn't fatal.
      engine.startMic().catch(() => undefined);
      setVoiceOn(true);
    }
  }, [stopSpeaking]);

  useEffect(() => {
    speakingRef.current = speaking;
    listeningRef.current = listening;
  }, [speaking, listening]);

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
    if (listeningRef.current) return engine.micLevel();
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
    stopSpeaking,
    handleEvent,
    getLevel,
  };
}
