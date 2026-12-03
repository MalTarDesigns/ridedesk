import { TestBed } from '@angular/core/testing';
import { MicButton } from './mic-button';
import { SPEECH_RECOGNITION, SpeechRecognizedEvent, SpeechRecognizer } from './speech';

/** Stands in for the browser's recognizer; the test plays the microphone. */
class StubRecognizer implements SpeechRecognizer {
  static last: StubRecognizer;
  lang = '';
  continuous = false;
  interimResults = true;
  onresult: ((event: SpeechRecognizedEvent) => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  onend: (() => void) | null = null;
  start = vi.fn();
  stop = vi.fn(() => this.onend?.());

  constructor() {
    StubRecognizer.last = this;
  }

  hear(...phrases: [string, boolean][]) {
    this.onresult?.({
      resultIndex: 0,
      results: phrases.map(([transcript, isFinal]) => ({ isFinal, 0: { transcript } })),
    });
  }
}

describe('MicButton', () => {
  async function render(recognizer: typeof StubRecognizer | null) {
    TestBed.configureTestingModule({
      providers: [{ provide: SPEECH_RECOGNITION, useValue: recognizer }],
    });
    const fixture = TestBed.createComponent(MicButton);
    const heard: string[] = [];
    fixture.componentInstance.heard.subscribe((text) => heard.push(text));
    await fixture.whenStable();
    const button = () => fixture.nativeElement.querySelector('button') as HTMLButtonElement | null;
    return { fixture, heard, button };
  }

  it('is hidden where the browser has no speech recognition', async () => {
    const { button } = await render(null);

    expect(button()).toBeNull();
  });

  it('listens on a tap and passes on each finished phrase', async () => {
    const { fixture, heard, button } = await render(StubRecognizer);
    expect(button()!.getAttribute('aria-label')).toBe('Dictate the booking');

    button()!.click();
    await fixture.whenStable();

    const recognizer = StubRecognizer.last;
    expect(recognizer.start).toHaveBeenCalled();
    expect(recognizer.interimResults).toBe(false);
    expect(button()!.getAttribute('aria-pressed')).toBe('true');
    expect(fixture.nativeElement.textContent).toContain('Listening');

    recognizer.hear([' Mr. Smith, JFK Friday 9pm ', true], ['four people', false]);
    expect(heard).toEqual(['Mr. Smith, JFK Friday 9pm']);
  });

  it('stops on a second tap', async () => {
    const { fixture, button } = await render(StubRecognizer);
    button()!.click();
    await fixture.whenStable();

    button()!.click();
    await fixture.whenStable();

    expect(StubRecognizer.last.stop).toHaveBeenCalled();
    expect(button()!.getAttribute('aria-pressed')).toBe('false');
    expect(button()!.getAttribute('aria-label')).toBe('Dictate the booking');
  });

  it('says when the microphone is blocked', async () => {
    const { fixture, button } = await render(StubRecognizer);
    button()!.click();
    await fixture.whenStable();

    StubRecognizer.last.onerror?.({ error: 'not-allowed' });
    StubRecognizer.last.onend?.();
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'microphone is blocked',
    );
    expect(button()!.getAttribute('aria-pressed')).toBe('false');
  });
});
