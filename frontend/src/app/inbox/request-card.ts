import { Clipboard } from '@angular/cdk/clipboard';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { RouterLink } from '@angular/router';
import { FormField } from '../booking-form/booking-form-api';
import {
  customerName,
  formatDateTime,
  formatMoney,
  pickupPlace,
  readableKey,
} from '../bookings/booking';
import { InboxItem } from './inbox-api';
import { Outcome, RequestActions } from './request-actions';

/**
 * One online request with everything the owner needs to decide: flags, quote,
 * the confirmation the customer would get, and any AI suggestion, then the
 * approve, edit and decline actions. The AI draft is only ever copied by the
 * owner; nothing here sends it.
 */
@Component({
  selector: 'app-request-card',
  imports: [RouterLink, MatButtonModule, RequestActions],
  templateUrl: './request-card.html',
  styleUrl: './request-card.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RequestCard {
  private readonly clipboard = inject(Clipboard);

  readonly request = input.required<InboxItem>();
  readonly formFields = input<FormField[] | null>(null);
  readonly businessId = input.required<string>();
  readonly timeZone = input.required<string>();
  /** The request was approved or declined, so it can leave the inbox. */
  readonly handled = output<Outcome>();

  protected readonly copied = signal(false);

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

  protected copyDraft(reply: string): void {
    this.copied.set(this.clipboard.copy(reply));
  }
}
