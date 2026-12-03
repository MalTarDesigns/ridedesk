import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import {
  FormControl,
  FormRecord,
  ReactiveFormsModule,
  ValidatorFn,
  Validators,
} from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Observable } from 'rxjs';
import { FormField } from '../booking-form/booking-form-api';
import { Booking, FieldValue, readableKey } from '../bookings/booking';
import { ApprovedBooking, InboxApi } from './inbox-api';
import { localInputValue } from './local-input';

type Mode = 'view' | 'edit' | 'confirm-decline';
type FieldControl = FormControl<string | number | null>;

export type Outcome =
  { action: 'approved'; booking: ApprovedBooking } | { action: 'declined'; booking: Booking };

/** The server's 422 shape: one problem per field, at `body.fields.<key>`. */
interface FieldProblem {
  loc: string[];
  msg: string;
}

/**
 * Approve, edit then approve, or decline one `requested` booking. Used by the
 * inbox cards and the booking detail screen. The server sends the customer's
 * confirmation after an approval; nothing here sends anything itself.
 */
@Component({
  selector: 'app-request-actions',
  imports: [ReactiveFormsModule, MatButtonModule, MatFormFieldModule, MatInputModule],
  templateUrl: './request-actions.html',
  styleUrl: './request-actions.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RequestActions {
  private readonly api = inject(InboxApi);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly editButton = viewChild('editButton', { read: ElementRef });
  private readonly declineButton = viewChild('declineButton', { read: ElementRef });

  readonly booking = input.required<Booking>();
  /** The business's booking form, for edits. Edit waits while it is null (loading). */
  readonly formFields = input<FormField[] | null>(null);
  readonly businessId = input.required<string>();
  readonly timeZone = input.required<string>();
  /** The request was approved or declined. */
  readonly handled = output<Outcome>();

  protected readonly id = computed(() => this.booking().id);
  protected readonly mode = signal<Mode>('view');
  // Every action button is disabled while one is in flight, so a double tap
  // sends one request. The server also locks the booking, so two phones cannot
  // both approve it.
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected form = new FormRecord<FieldControl>({});

  protected approve(): void {
    this.run(this.api.approve(this.businessId(), this.id()), (booking) =>
      this.handled.emit({ action: 'approved', booking }),
    );
  }

  protected startEdit(): void {
    const booking = this.booking();
    this.form = new FormRecord<FieldControl>(
      Object.fromEntries(
        (this.formFields() ?? []).map((field) => [
          field.key,
          new FormControl(initialValue(field, booking, this.timeZone()), validatorsFor(field)),
        ]),
      ),
    );
    this.error.set(null);
    this.show('edit');
  }

  protected saveAndApprove(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const fields: Record<string, FieldValue> = {};
    for (const field of this.formFields() ?? []) {
      fields[field.key] = submittedValue(field, this.form.controls[field.key].value);
    }
    this.run(this.api.approve(this.businessId(), this.id(), fields), (booking) =>
      this.handled.emit({ action: 'approved', booking }),
    );
  }

  protected askDecline(): void {
    this.error.set(null);
    this.show('confirm-decline');
  }

  protected decline(): void {
    this.run(this.api.decline(this.businessId(), this.id()), (booking) =>
      this.handled.emit({ action: 'declined', booking }),
    );
  }

  /** Back to the buttons, with focus on the one that opened the form or the question. */
  protected cancel(): void {
    const opener = this.mode() === 'edit' ? this.editButton : this.declineButton;
    this.error.set(null);
    this.mode.set('view');
    afterNextRender(() => opener()?.nativeElement.focus(), { injector: this.injector });
  }

  /**
   * Switch to the edit form or the decline question and move focus to its
   * heading, so keyboard and screen reader users land where the content changed.
   */
  private show(mode: 'edit' | 'confirm-decline'): void {
    this.mode.set(mode);
    const target = `#${CSS.escape(`${this.id()}-${mode === 'edit' ? 'edit' : 'decline'}`)}`;
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>(target)?.focus(), {
      injector: this.injector,
    });
  }

  protected fieldError(key: string): string | null {
    const errors = this.form.controls[key]?.errors;
    if (!errors) return null;
    if (errors['server']) return errors['server'];
    if (errors['required']) return 'This field is required';
    if (errors['email']) return 'Enter a valid email address';
    if (errors['min']) return 'Enter 0 or more';
    return 'Check this value';
  }

  private run<T>(request: Observable<T>, done: (value: T) => void): void {
    // A second tap before the buttons show as disabled sends nothing.
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    request.subscribe({
      next: (value) => {
        this.busy.set(false);
        this.mode.set('view');
        done(value);
      },
      error: (error: HttpErrorResponse) => {
        this.busy.set(false);
        this.error.set(this.explain(error));
      },
    });
  }

  private explain(error: HttpErrorResponse): string {
    const detail: unknown = error.error?.detail;
    if (error.status === 409 && typeof detail === 'string') {
      return detail === 'That time is no longer available'
        ? 'That time is no longer free. Edit the pickup time or decline the request.'
        : `${detail}.`;
    }
    if (error.status === 422 && Array.isArray(detail)) {
      const problems = (detail as FieldProblem[]).map((problem) => ({
        key: String(problem.loc.at(-1)),
        msg: problem.msg,
      }));
      if (this.mode() === 'edit') {
        for (const { key, msg } of problems) {
          const control = this.form.controls[key];
          control?.setErrors({ server: capitalise(msg) });
          control?.markAsTouched();
        }
        return 'Some fields need a fix before approving.';
      }
      return problems.map(({ key, msg }) => `${readableKey(key)}: ${msg}.`).join(' ');
    }
    return 'Could not reach RideDesk. Check the connection and try again.';
  }
}

/** One line on what happened, for a live region: the action and the confirmation's fate. */
export function outcomeMessage(name: string, outcome: Outcome): string {
  if (outcome.action === 'declined') return `${name}: request declined. Nothing was sent.`;
  const { sent, problem } = outcome.booking.confirmation;
  return sent
    ? `${name}: request approved. Confirmation sent.`
    : `${name}: request approved. The confirmation was not sent: ${problem}.`;
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function validatorsFor(field: FormField): ValidatorFn[] {
  const validators: ValidatorFn[] = [];
  if (field.required) validators.push(Validators.required);
  if (field.type === 'email') validators.push(Validators.email);
  if (field.type === 'number') validators.push(Validators.min(0));
  return validators;
}

function initialValue(
  field: FormField,
  booking: Booking,
  timeZone: string,
): string | number | null {
  // The saved instant, shown as the business's local time the input expects.
  if (field.key === 'pickup_at') return localInputValue(booking.pickup_at, timeZone);
  const value = booking.fields[field.key];
  if (value === undefined || value === null || typeof value === 'boolean') return null;
  if (field.type === 'datetime' && typeof value === 'string') return value.slice(0, 16);
  return value;
}

/** What the API takes: numbers as numbers, text trimmed, and blanks as null. */
function submittedValue(field: FormField, value: string | number | null): FieldValue {
  if (value === null || value === '') return null;
  if (field.type === 'number') return Number(value);
  const text = String(value).trim();
  return text === '' ? null : text;
}
