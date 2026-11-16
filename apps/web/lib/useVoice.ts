"use client";

// Voice in and voice out, using what the browser already has built in:
//
//   Speech recognition (speech -> text): the Web Speech API. Chrome and Edge
//   send the microphone audio to a speech service and return text.
//
//   Speech synthesis (text -> speech): the browser's own voices.
//
// Both are free and need no keys, which makes them the right first version.
// Their limits (Chrome/Edge only, robotic voices, no talking over Rain) are
// what the later upgrade to dedicated speech services fixes.

import { useCallback, useEffect, useRef, useState } from "react";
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

  const speak = useCallback((text: string) => {
    const cleaned = cleanForSpeech(text);
    if (!cleaned) return;

    const generation = generationRef.current;
    const utterance = new SpeechSynthesisUtterance(cleaned);
    utterance.lang = SPEECH_LANG;
    utterance.rate = 1.05;

    const finished = () => {
      if (generation !== generationRef.current) return; // stopped meanwhile
      pendingRef.current = Math.max(0, pendingRef.current - 1);
      if (pendingRef.current === 0) setSpeaking(false);
    };
    utterance.onend = finished;
    utterance.onerror = finished;

    pendingRef.current += 1;
    setSpeaking(true);
    // The browser keeps its own queue, so sentences play one after another.
    window.speechSynthesis.speak(utterance);
  }, []);

  const stopSpeaking = useCallback(() => {
    generationRef.current += 1;
    pendingRef.current = 0;
    bufferRef.current = "";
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
        const { sentences, rest } = takeSentences(bufferRef.current + event.text);
        bufferRef.current = rest;
        sentences.forEach(speak);
      } else if (event.type === "done") {
        // Speak whatever is left that never reached a full stop.
        const rest = bufferRef.current;
        bufferRef.current = "";
        speak(rest);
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
      recognitionRef.current?.abort();
      recognitionRef.current = null;
      setListening(false);
      setInterim("");
      return;
    }

    function start() {
      if (!RecognitionImpl || !wantListeningRef.current) return;

      const recognition = new RecognitionImpl();
      recognition.lang = SPEECH_LANG;
      recognition.continuous = false; // one utterance, then it ends
      recognition.interimResults = true; // show words as they're heard

      recognition.onresult = (event) => {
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
      wantListeningRef.current = false;
      recognitionRef.current?.abort();
      recognitionRef.current = null;
    };
  }, [wantListening]);

  const toggleVoice = useCallback(() => {
    setVoiceError(null);
    if (voiceOnRef.current) stopSpeaking();
    setVoiceOn(!voiceOnRef.current);
  }, [stopSpeaking]);

  return {
    supported,
    voiceOn,
    listening,
    speaking,
    interim,
    voiceError,
    toggleVoice,
    stopSpeaking,
    handleEvent,
  };
}
