import { Clipboard } from '@angular/cdk/clipboard';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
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
import { RouterLink } from '@angular/router';
import { Observable } from 'rxjs';
import {
  Booking,
  FieldValue,
  customerName,
  formatDateTime,
  formatMoney,
  pickupPlace,
  readableKey,
} from '../bookings/booking';
import { FormField, InboxApi, InboxItem } from './inbox-api';
import { localInputValue } from './local-input';

type Mode = 'view' | 'edit' | 'confirm-decline';
type FieldControl = FormControl<string | number | null>;

export interface Outcome {
  action: 'approved' | 'declined';
  booking: Booking;
}

/** The server's 422 shape: one problem per field, at `body.fields.<key>`. */
interface FieldProblem {
  loc: string[];
  msg: string;
}

/**
 * One online request with everything the owner needs to decide: flags, quote,
 * the confirmation the customer would get, and any AI suggestion. Approve,
 * edit then approve, or decline. Nothing here sends anything; the server sends
 * the confirmation only after an approval.
 */
@Component({
  selector: 'app-request-card',
  imports: [ReactiveFormsModule, RouterLink, MatButtonModule, MatFormFieldModule, MatInputModule],
  templateUrl: './request-card.html',
  styleUrl: './request-card.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RequestCard {
  private readonly api = inject(InboxApi);
  private readonly clipboard = inject(Clipboard);

  readonly request = input.required<InboxItem>();
  readonly formFields = input.required<FormField[]>();
  readonly businessId = input.required<string>();
  readonly timeZone = input.required<string>();
  /** The request was approved or declined, so it can leave the inbox. */
  readonly handled = output<Outcome>();

  protected readonly mode = signal<Mode>('view');
  // Every action button is disabled while one is in flight, so a double tap
  // sends one request. The server also locks the booking, so two phones cannot
  // both approve it.
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly copied = signal(false);
  protected form = new FormRecord<FieldControl>({});

  protected readonly view = computed(() => {
    const request = this.request();
    const quote = request.quote;
    return {
      id: request.id,
      name: customerName(request),
      when: formatDateTime(request.pickup_at, this.timeZone()),
      pickup: pickupPlace(request),
      total: quote ? formatMoney(quote.total, quote.currency) : null,
      flags: request.flags.map((flag) => ({ ...flag, label: readableKey(flag.key) })),
      confirmation: request.confirmation,
      suggestion: request.ai_suggestion && {
        ...request.ai_suggestion,
        flags: request.ai_suggestion.flags.map((flag) => ({
          ...flag,
          label: readableKey(flag.key),
        })),
      },
    };
  });

  protected approve(): void {
    const request = this.request();
    this.send(this.api.approve(this.businessId(), request.id), 'approved');
  }

  protected startEdit(): void {
    const request = this.request();
    this.form = new FormRecord<FieldControl>(
      Object.fromEntries(
        this.formFields().map((field) => [
          field.key,
          new FormControl(initialValue(field, request, this.timeZone()), validatorsFor(field)),
        ]),
      ),
    );
    this.error.set(null);
    this.mode.set('edit');
  }

  protected saveAndApprove(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const fields: Record<string, FieldValue> = {};
    for (const field of this.formFields()) {
      fields[field.key] = submittedValue(field, this.form.controls[field.key].value);
    }
    this.send(this.api.approve(this.businessId(), this.request().id, fields), 'approved');
  }

  protected askDecline(): void {
    this.error.set(null);
    this.mode.set('confirm-decline');
  }

  protected decline(): void {
    this.send(this.api.decline(this.businessId(), this.request().id), 'declined');
  }

  protected cancel(): void {
    this.error.set(null);
    this.mode.set('view');
  }

  protected copyDraft(reply: string): void {
    this.copied.set(this.clipboard.copy(reply));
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

  private send(request: Observable<Booking>, action: Outcome['action']): void {
    this.busy.set(true);
    this.error.set(null);
    request.subscribe({
      next: (booking) => this.handled.emit({ action, booking }),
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
  request: InboxItem,
  timeZone: string,
): string | number | null {
  // The saved instant, shown as the business's local time the input expects.
  if (field.key === 'pickup_at') return localInputValue(request.pickup_at, timeZone);
  const value = request.fields[field.key];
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
