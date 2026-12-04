import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  signal,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import {
  FormControl,
  FormGroup,
  ReactiveFormsModule,
  ValidatorFn,
  Validators,
} from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { Router, RouterLink } from '@angular/router';
import {
  Observable,
  catchError,
  debounceTime,
  distinctUntilChanged,
  forkJoin,
  map,
  of,
  startWith,
  switchMap,
} from 'rxjs';
import {
  BookingCreated,
  FieldValue,
  ViewState,
  formatMoney,
  readableKey,
} from '../bookings/booking';
import { BookingNotice } from '../bookings/booking-notice';
import { BookingsApi } from '../bookings/bookings-api';
import { AuthService } from '../core/auth.service';
import {
  BookingFormApi,
  BookingFormConfig,
  BookingPreview,
  FormField,
  IntakeParse,
  TRIP_KEYS,
  TripDetails,
} from './booking-form-api';
import { QuickAddNote } from './quick-add-note';

/** Below this the owner should check a value read from his note (the parser's own cut-off). */
export const LOW_CONFIDENCE = 0.6;
/** How long typing must pause before the price and calendar are asked again. */
export const PREVIEW_DEBOUNCE_MS = 400;
const PRICE = /^\d{1,6}(\.\d{1,2})?$/;

type FieldControls = Record<string, FormControl<FieldValue>>;
type Highlight = 'check' | 'missing';

/** What the quick-add note gave the form. */
interface Prefill {
  note: string;
  /** False when the note could not be read (AI off, failed, or unreachable). */
  read: boolean;
  filled: number;
  /** How many fields are marked to check or as missing. */
  toCheck: number;
  highlights: Record<string, Highlight>;
  /** The field the unread note was put in, so nothing typed is lost. */
  noteField: FormField | null;
}

interface LoadedForm {
  config: BookingFormConfig;
  form: FormGroup<FieldControls>;
  prefill: Prefill | null;
}

type PreviewState = { status: 'idle' } | ViewState<BookingPreview>;

/**
 * The owner's phone booking form, drawn from the business's configured fields.
 *
 * Opened from quick-add, it first sends the note to the AI parser and fills in
 * what comes back, marking what to check. When that fails, it is the plain form
 * with the note kept in a text field. Either way, code prices the trip and
 * checks the calendar as he types, and his own price wins when he sets one.
 */
@Component({
  selector: 'app-booking-form-page',
  imports: [
    ReactiveFormsModule,
    RouterLink,
    MatButtonModule,
    MatCheckboxModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSelectModule,
  ],
  templateUrl: './booking-form-page.html',
  styleUrl: './booking-form-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingFormPage {
  private readonly api = inject(BookingFormApi);
  private readonly bookings = inject(BookingsApi);
  private readonly router = inject(Router);
  private readonly notice = inject(BookingNotice);
  private readonly host: HTMLElement = inject(ElementRef).nativeElement;
  // The route guard only lets a logged-in owner in.
  private readonly businessId = inject(AuthService).owner()!.business_id;

  protected readonly note = inject(QuickAddNote).take();

  private readonly reload = signal(0);

  protected readonly state = toSignal(
    toObservable(this.reload).pipe(switchMap(() => this.load())),
    { initialValue: { status: 'loading' } as ViewState<LoadedForm> },
  );

  protected readonly price = new FormControl('', {
    nonNullable: true,
    validators: [Validators.pattern(PRICE), Validators.min(0.01)],
  });
  protected readonly sendConfirmation = new FormControl(true, { nonNullable: true });

  /** The quote and the calendar answer, refreshed as the trip details change. */
  protected readonly preview = toSignal(
    toObservable(this.state).pipe(
      switchMap((state) => (state.status === 'done' ? this.previews(state.value.form) : of(IDLE))),
    ),
    { initialValue: IDLE },
  );

  private readonly priceValue = toSignal(this.price.valueChanges, { initialValue: '' });

  /** How the owner's price compares with the quote, as he types it. */
  protected readonly priceComparison = computed(() => {
    const price = this.priceValue().trim();
    const preview = this.preview();
    if (!PRICE.test(price) || preview.status !== 'done' || !preview.value.quote) return null;
    const { total, currency } = preview.value.quote;
    const difference = cents(price) - cents(total);
    if (difference === 0) return 'The same as the quote.';
    const amount = formatMoney((Math.abs(difference) / 100).toFixed(2), currency);
    return `${amount} ${difference > 0 ? 'more' : 'less'} than the quote. Your price will be charged.`;
  });

  protected readonly submitting = signal(false);
  protected readonly submitError = signal<string | null>(null);

  protected retry(): void {
    this.reload.update((n) => n + 1);
  }

  protected submit({ config, form }: LoadedForm): void {
    // The button is disabled while saving; this also covers Enter.
    if (this.submitting()) return;
    if (form.invalid || this.price.invalid) {
      form.markAllAsTouched();
      this.price.markAsTouched();
      this.submitError.set('Some details need fixing. They are marked above.');
      this.focusFirstInvalid(config, form);
      return;
    }
    this.submitting.set(true);
    this.submitError.set(null);
    this.bookings
      .createPhoneBooking(this.businessId, {
        fields: cleaned(form),
        price: this.price.value.trim() || null,
        send_confirmation: this.sendConfirmation.value,
      })
      .subscribe({
        next: (booking) => {
          this.notice.set(booking.id, bookedNotice(booking));
          void this.router.navigateByUrl(`/bookings/${booking.id}`);
        },
        error: (error: unknown) => {
          this.showServerProblems(error, form);
          this.submitting.set(false);
        },
      });
  }

  protected errorFor(control: FormControl<unknown>): string {
    const errors = control.errors ?? {};
    if (errors['server']) return errors['server'];
    if (errors['required']) return 'This is needed to book.';
    if (errors['email']) return 'Enter an email like name@example.com.';
    if (errors['min']) return 'Enter 0 or more.';
    return '';
  }

  protected priceError(): string {
    return this.price.errors?.['server'] ?? 'Enter an amount more than 0, like 150 or 149.50.';
  }

  protected optionLabel(option: string): string {
    return readableKey(option);
  }

  protected readableList(keys: string[]): string {
    return keys.map((key) => readableKey(key).toLowerCase()).join(', ');
  }

  protected formatMoney(amount: string, currency: string): string {
    return formatMoney(amount, currency);
  }

  protected currencySymbol(currency: string): string {
    const parts = new Intl.NumberFormat('en-US', { style: 'currency', currency }).formatToParts(0);
    return parts.find((part) => part.type === 'currency')?.value ?? currency;
  }

  private load(): Observable<ViewState<LoadedForm>> {
    const note = this.note;
    return forkJoin({
      config: this.api.form(this.businessId),
      // A failed parse is not an error: the plain form opens with the note kept.
      parse: note
        ? this.api.parse(this.businessId, note).pipe(catchError(() => of(null)))
        : of(null),
    }).pipe(
      map(({ config, parse }): ViewState<LoadedForm> => ({
        status: 'done',
        value: build(config, note, parse),
      })),
      startWith<ViewState<LoadedForm>>({ status: 'loading' }),
      catchError(() =>
        of<ViewState<LoadedForm>>({
          status: 'error',
          message: 'Could not load the booking form. Try again.',
        }),
      ),
    );
  }

  private previews(form: FormGroup<FieldControls>): Observable<PreviewState> {
    return form.valueChanges.pipe(
      startWith(null),
      map(() => tripDetails(form)),
      debounceTime(PREVIEW_DEBOUNCE_MS),
      distinctUntilChanged((a, b) => JSON.stringify(a) === JSON.stringify(b)),
      // switchMap drops an older answer, so a slow one never replaces a newer one.
      switchMap((details) =>
        details.pickup_at
          ? this.api.preview(this.businessId, details).pipe(
              map((value): PreviewState => ({ status: 'done', value })),
              startWith<PreviewState>({ status: 'loading' }),
              catchError(() =>
                of<PreviewState>({
                  status: 'error',
                  message: 'Could not price this yet. Check the date, time and hours.',
                }),
              ),
            )
          : of(IDLE),
      ),
    );
  }

  /** Put each problem the API found on its field. */
  private showServerProblems(error: unknown, form: FormGroup<FieldControls>): void {
    if (!(error instanceof HttpErrorResponse)) {
      this.submitError.set('Could not save the booking. Try again.');
      return;
    }
    if (error.status === HttpStatusCode.Conflict) {
      this.submitError.set('That time is not available. Choose another time.');
      return;
    }
    const problems: { loc?: unknown[]; msg?: string }[] =
      error.status === HttpStatusCode.UnprocessableEntity && Array.isArray(error.error?.detail)
        ? error.error.detail
        : [];
    if (!problems.length) {
      this.submitError.set('Could not save the booking. Check your connection and try again.');
      return;
    }
    for (const { loc = [], msg = 'Check this.' } of problems) {
      const control =
        loc[1] === 'fields'
          ? form.controls[String(loc[2])]
          : loc[1] === 'price'
            ? this.price
            : null;
      control?.setErrors({ server: capitalize(msg) + '.' });
      control?.markAsTouched();
    }
    this.submitError.set('Some details need fixing. They are marked above.');
  }

  private focusFirstInvalid(config: BookingFormConfig, form: FormGroup<FieldControls>): void {
    const field = config.fields.find((f) => form.controls[f.key].invalid);
    const id = field ? `field-${field.key}` : this.price.invalid ? 'owner-price' : null;
    if (id) this.host.querySelector<HTMLElement>(`#${id}`)?.focus();
  }
}

const IDLE: PreviewState = { status: 'idle' };

function validatorsFor(field: FormField): ValidatorFn[] {
  const validators = field.required ? [Validators.required] : [];
  if (field.type === 'email') validators.push(Validators.email);
  if (field.type === 'number') validators.push(Validators.min(0));
  return validators;
}

function build(
  config: BookingFormConfig,
  note: string | null,
  parse: IntakeParse | null,
): LoadedForm {
  const form = new FormGroup<FieldControls>(
    Object.fromEntries(
      config.fields.map((field) => [
        field.key,
        new FormControl<FieldValue>(null, {
          validators: validatorsFor(field),
          // An address can cost a paid maps lookup, so it counts once the
          // owner leaves the field, not at every pause in his typing.
          updateOn: field.type === 'address' ? 'blur' : 'change',
        }),
      ]),
    ),
  );
  if (note === null) return { config, form, prefill: null };

  if (!parse || parse.fallback) {
    const noteField = config.fields.find((field) => field.type === 'textarea') ?? null;
    if (noteField) form.controls[noteField.key].setValue(note);
    return {
      config,
      form,
      prefill: { note, read: false, filled: 0, toCheck: 0, highlights: {}, noteField },
    };
  }

  const highlights: Record<string, Highlight> = {};
  let filled = 0;
  for (const field of config.fields) {
    const parsed = parse.fields[field.key];
    if (!parsed) continue;
    form.controls[field.key].setValue(toControlValue(field, parsed.value));
    filled++;
    if (parsed.confidence < LOW_CONFIDENCE) highlights[field.key] = 'check';
  }
  for (const key of parse.unclear) if (key in form.controls) highlights[key] = 'check';
  for (const key of parse.missing) if (key in form.controls) highlights[key] ??= 'missing';
  const toCheck = Object.keys(highlights).length;
  return {
    config,
    form,
    prefill: { note, read: true, filled, toCheck, highlights, noteField: null },
  };
}

/** A parsed value as the control holds it. */
function toControlValue(field: FormField, value: string | number): FieldValue {
  // The parser sends datetimes with the business's offset; a datetime-local
  // input takes the wall-clock part, which is the business's local time.
  if (field.type === 'datetime' && typeof value === 'string') return value.slice(0, 16);
  return value;
}

/** The form's answers as the API takes them: strings trimmed, blanks left out. */
function cleaned(form: FormGroup<FieldControls>): Record<string, FieldValue> {
  const fields: Record<string, FieldValue> = {};
  for (const [key, control] of Object.entries(form.controls)) {
    const value = typeof control.value === 'string' ? control.value.trim() : control.value;
    if (value !== null && value !== '') fields[key] = value;
  }
  return fields;
}

function tripDetails(form: FormGroup<FieldControls>): TripDetails {
  const fields = cleaned(form);
  const details: TripDetails = {};
  for (const key of TRIP_KEYS) if (key in fields) details[key] = fields[key];
  return details;
}

/** What the detail screen says first: booked, and whether the confirmation went out. */
function bookedNotice({ confirmation }: BookingCreated): string {
  if (!confirmation) return 'Booked.';
  if (confirmation.sent) return 'Booked. Confirmation sent.';
  return `Booked, but the confirmation was not sent: ${confirmation.problem ?? 'unknown reason'}.`;
}

function cents(amount: string): number {
  return Math.round(Number(amount) * 100);
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
