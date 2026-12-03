import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { QuickAdd } from './quick-add';
import { QuickAddNote } from './quick-add-note';
import { SPEECH_RECOGNITION, SpeechRecognizedEvent } from './speech';

describe('QuickAdd', () => {
  let navigate: ReturnType<typeof vi.spyOn>;

  async function render(speech: unknown = null) {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: SPEECH_RECOGNITION, useValue: speech }],
    });
    navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(QuickAdd);
    await fixture.whenStable();
    const box = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    return { fixture, box };
  }

  function type(box: HTMLTextAreaElement, value: string) {
    box.value = value;
    box.dispatchEvent(new Event('input'));
  }

  it('hands the note to the booking form and opens it', async () => {
    const { fixture, box } = await render();
    type(box, '  JFK Fri 9pm, 4 people  ');

    fixture.nativeElement.querySelector('button[type="submit"]').click();
    await fixture.whenStable();

    expect(navigate).toHaveBeenCalledWith('/bookings/new');
    expect(TestBed.inject(QuickAddNote).take()).toBe('JFK Fri 9pm, 4 people');
  });

  it('asks for a note before filling in the form', async () => {
    const { fixture, box } = await render();
    type(box, '   ');

    fixture.nativeElement.querySelector('button[type="submit"]').click();
    await fixture.whenStable();

    expect(navigate).not.toHaveBeenCalled();
    expect(fixture.nativeElement.textContent).toContain('Type or say the booking first.');
  });

  it('links to the plain form for entering a booking by hand', async () => {
    const { fixture } = await render();

    const link = fixture.nativeElement.querySelector('a');
    expect(link.textContent).toContain('Enter by hand');
    expect(link.getAttribute('href')).toBe('/bookings/new');
  });

  it('has no mic button where the browser cannot listen', async () => {
    const { fixture } = await render(null);

    expect(fixture.nativeElement.querySelector('app-mic-button button')).toBeNull();
  });

  it('adds what was dictated to the note', async () => {
    let recognizer!: { onresult: ((event: SpeechRecognizedEvent) => void) | null };
    class Stub {
      onresult = null;
      onerror = null;
      onend = null;
      start = vi.fn();
      stop = vi.fn();
      abort = vi.fn();
      constructor() {
        // eslint-disable-next-line @typescript-eslint/no-this-alias
        recognizer = this;
      }
    }
    const { fixture, box } = await render(Stub);
    type(box, 'Mr. Smith,');

    fixture.nativeElement.querySelector('app-mic-button button').click();
    await fixture.whenStable();
    recognizer.onresult?.({
      resultIndex: 0,
      results: [{ isFinal: true, 0: { transcript: 'JFK Friday at 9pm' } }],
    });
    await fixture.whenStable();

    expect(box.value).toBe('Mr. Smith, JFK Friday at 9pm');
  });
});
