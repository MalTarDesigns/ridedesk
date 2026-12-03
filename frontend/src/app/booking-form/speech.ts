import { DOCUMENT } from '@angular/common';
import { InjectionToken, inject } from '@angular/core';

/** The slice of the Web Speech API's `SpeechRecognition` the mic button uses. */
export interface SpeechRecognizer {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechRecognizedEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

export interface SpeechRecognizedEvent {
  resultIndex: number;
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
}

export type SpeechRecognizerConstructor = new () => SpeechRecognizer;

/**
 * The browser's speech recognizer, or null where there is none (Firefox, for
 * one). Chrome and Safari still name it `webkitSpeechRecognition`. A token, so
 * unit tests can hand in a stub instead of a real microphone.
 */
export const SPEECH_RECOGNITION = new InjectionToken<SpeechRecognizerConstructor | null>(
  'SPEECH_RECOGNITION',
  {
    providedIn: 'root',
    factory: () => {
      const view = inject(DOCUMENT).defaultView as unknown as {
        SpeechRecognition?: SpeechRecognizerConstructor;
        webkitSpeechRecognition?: SpeechRecognizerConstructor;
      } | null;
      return view?.SpeechRecognition ?? view?.webkitSpeechRecognition ?? null;
    },
  },
);
