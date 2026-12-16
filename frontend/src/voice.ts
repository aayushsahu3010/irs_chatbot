import type { LanguageCode } from "./types";

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionErrorEventLike {
  error: string;
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  maxAlternatives: number;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechCtor(): SpeechRecognitionCtor | null {
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition || win.webkitSpeechRecognition || null;
}

export function isVoiceRecognitionSupported(): boolean {
  return Boolean(getSpeechCtor());
}

export function isTtsSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

export function recognitionLocaleForLanguage(lang: LanguageCode): string {
  return lang === "hi" || lang === "hinglish" ? "hi-IN" : "en-IN";
}

export interface VoiceSession {
  stop: () => void;
}

export function startVoiceRecognition(
  lang: LanguageCode,
  callbacks: {
    onTranscript: (text: string, isFinal: boolean) => void;
    onError: (code: "denied" | "unavailable" | "aborted" | "other") => void;
    onEnd: () => void;
  }
): VoiceSession | null {
  const Ctor = getSpeechCtor();
  if (!Ctor) {
    callbacks.onError("unavailable");
    return null;
  }

  try {
    const recognition = new Ctor();
    recognition.lang = recognitionLocaleForLanguage(lang);
    recognition.interimResults = true;
    recognition.continuous = false;
    recognition.maxAlternatives = 1;

    recognition.onresult = (event) => {
      let combined = "";
      let isFinal = false;
      for (let i = 0; i < event.results.length; i += 1) {
        const res = event.results[i];
        combined += res[0]?.transcript || "";
        if (res.isFinal) isFinal = true;
      }
      callbacks.onTranscript(combined.trim(), isFinal);
    };

    recognition.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        callbacks.onError("denied");
      } else if (event.error === "aborted") {
        callbacks.onError("aborted");
      } else if (event.error === "audio-capture" || event.error === "not-supported") {
        callbacks.onError("unavailable");
      } else {
        callbacks.onError("other");
      }
    };

    recognition.onend = () => {
      callbacks.onEnd();
    };

    recognition.start();
    return {
      stop: () => {
        try {
          recognition.stop();
        } catch {
          try {
            recognition.abort();
          } catch {
            // Ignore cleanup failure
          }
        }
      },
    };
  } catch {
    callbacks.onError("unavailable");
    return null;
  }
}

export function speakText(text: string, lang: LanguageCode | "en" | "hi" | "hinglish", onDone: () => void): boolean {
  if (!isTtsSupported()) return false;
  try {
    window.speechSynthesis.cancel();
    const clean = text.replace(/\[\d+\]/g, "").trim();
    if (!clean) return false;
    const utterance = new SpeechSynthesisUtterance(clean);
    utterance.lang = lang === "hi" ? "hi-IN" : "en-IN";
    utterance.rate = 1.0;
    utterance.onend = onDone;
    utterance.onerror = onDone;
    window.speechSynthesis.speak(utterance);
    return true;
  } catch {
    onDone();
    return false;
  }
}

export function stopSpeaking(): void {
  if (isTtsSupported()) {
    try {
      window.speechSynthesis.cancel();
    } catch {
      // Ignore
    }
  }
}
