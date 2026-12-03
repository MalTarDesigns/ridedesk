import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  inject,
  output,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { SPEECH_RECOGNITION, SpeechRecognizer } from './speech';

/**
 * Dictation for the quick-add box. Renders nothing where the browser has no
 * speech recognition, so the owner never sees a button that cannot work.
 */
@Component({
  selector: 'app-mic-button',
  imports: [MatButtonModule],
  templateUrl: './mic-button.html',
  styleUrl: './mic-button.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MicButton {
  private readonly Recognizer = inject(SPEECH_RECOGNITION);
  private readonly lang = inject(DOCUMENT).documentElement.lang || 'en-US';
  private recognizer: SpeechRecognizer | null = null;

  /** Each finished phrase, as the browser heard it. */
  readonly heard = output<string>();

  protected readonly supported = this.Recognizer !== null;
  protected readonly listening = signal(false);
  protected readonly error = signal<string | null>(null);

  constructor() {
    inject(DestroyRef).onDestroy(() => this.recognizer?.stop());
  }

  protected toggle(): void {
    if (this.listening()) {
      this.recognizer?.stop();
      return;
    }
    this.error.set(null);
    this.recognizer ??= this.create();
    this.recognizer.start();
    this.listening.set(true);
  }

  private create(): SpeechRecognizer {
    const recognizer = new this.Recognizer!();
    recognizer.lang = this.lang;
    recognizer.continuous = true;
    recognizer.interimResults = false;
    recognizer.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        const text = result[0].transcript.trim();
        if (result.isFinal && text) this.heard.emit(text);
      }
    };
    recognizer.onerror = (event) => {
      this.error.set(
        event.error === 'not-allowed' || event.error === 'service-not-allowed'
          ? 'The microphone is blocked. Allow it in the browser settings, or type instead.'
          : 'Could not hear that. Try again, or type instead.',
      );
    };
    recognizer.onend = () => this.listening.set(false);
    return recognizer;
  }
}
