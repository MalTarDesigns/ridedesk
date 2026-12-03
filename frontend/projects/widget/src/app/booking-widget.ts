import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  InjectionToken,
  Injector,
  ViewEncapsulation,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { brandingTokens } from './branding';
import {
  ApiError,
  BookingReceipt,
  FieldValues,
  PublicConfig,
  PublicFormField,
  WidgetApi,
} from './widget-api';

/** Where the API lives when the page does not say: the origin the script came from. */
export const SCRIPT_ORIGIN = new InjectionToken<string>('SCRIPT_ORIGIN');

const NO_ESTIMATE = 'No estimate right now. You can still send your request.';

/** How long the quote waits for typing to stop before it asks the API. */
export const QUOTE_DELAY_MS = 400;

const INPUT_TYPES: Partial<Record<PublicFormField['type'], string>> = {
  datetime: 'datetime-local',
  email: 'email',
  number: 'number',
  phone: 'tel',
};
const AUTOCOMPLETE: Partial<Record<PublicFormField['type'], string>> = {
  email: 'email',
  phone: 'tel',
};

/**
 * The booking form a business embeds on its website as
 * `<ridedesk-booking-widget business-id="...">`. Its name, branding and fields
 * come from the API, so one build serves every business. Shadow DOM keeps the
 * page's styles out and the widget's styles in.
 */
@Component({
  selector: 'app-booking-widget',
  templateUrl: './booking-widget.html',
  styleUrl: './booking-widget.scss',
  encapsulation: ViewEncapsulation.ShadowDom,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BookingWidget {
  private readonly api = inject(WidgetApi);
  private readonly scriptOrigin = inject(SCRIPT_ORIGIN);

  /** The `business-id` attribute. */
  readonly businessId = input.required<string>();
  /** The `api-url` attribute, when the API is not where the script came from. */
  readonly apiUrl = input<string>();

  private readonly baseUrl = computed(() =>
    (this.apiUrl() || this.scriptOrigin).replace(/\/+$/, ''),
  );

  protected readonly config = resource({
    params: () => ({ apiUrl: this.baseUrl(), businessId: this.businessId() }),
    loader: ({ params, abortSignal }) =>
      this.api.config(params.apiUrl, params.businessId, abortSignal),
  });
  protected readonly brandStyle = computed(() =>
    this.config.hasValue() ? brandingTokens(this.config.value().branding) : {},
  );

  protected readonly values = signal<Record<string, string>>({});

  /** The quote inputs, once every required one is filled in. Typing in other
   * fields leaves it equal, so the quote is not asked for again. */
  private readonly quoteDetails = computed(
    () => {
      if (!this.config.hasValue()) return undefined;
      const config = this.config.value();
      const fields = config.form_fields.filter((f) => config.quote_fields.includes(f.key));
      if (fields.some((f) => f.required && !this.values()[f.key]?.trim())) return undefined;
      return { ...this.target(), details: toApiValues(fields, this.values()) };
    },
    { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) },
  );
  protected readonly quote = resource({
    params: () => this.quoteDetails(),
    loader: async ({ params, abortSignal }) => {
      await delay(QUOTE_DELAY_MS, abortSignal);
      return this.api.quote(params.apiUrl, params.businessId, params.details, abortSignal);
    },
  });
  /**
   * Why there is no estimate. An empty detail the quote needs is asked for, a
   * filled-in one it rejected is named with the API's reason, and anything
   * else (the distance could not be worked out) uses the API's own wording,
   * which is written for customers.
   */
  protected readonly quoteNotice = computed(() => {
    const error = this.quote.error();
    if (!error) return null;
    if (!(error instanceof ApiError) || !this.config.hasValue()) return NO_ESTIMATE;
    const fields = this.config.value().form_fields.filter((f) => f.key in error.problems);
    const empty = fields.filter((f) => !this.value(f.key).trim());
    const filled = fields.filter((f) => this.value(f.key).trim());
    const parts = [];
    if (empty.length) parts.push(`add: ${empty.map((f) => f.label).join(', ')}`);
    for (const f of filled) parts.push(`check ${f.label}: ${error.problems[f.key]}`);
    if (parts.length) return `To see an estimate, ${parts.join('; ')}.`;
    const messages = Object.values(error.problems);
    return messages.length ? messages.join(' ') : NO_ESTIMATE;
  });

  protected readonly sending = signal(false);
  /** The receipt for the request, once it is sent. */
  protected readonly receipt = signal<BookingReceipt | null>(null);
  protected readonly problems = signal<Record<string, string>>({});
  /** The honeypot's value: a field hidden from people, so only bots fill it in. */
  protected readonly trap = signal('');
  protected readonly submitError = signal<string | null>(null);

  private readonly confirmation = viewChild<ElementRef<HTMLElement>>('confirmation');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  constructor() {
    // Move focus to the confirmation, so a screen reader announces it.
    effect(() => this.confirmation()?.nativeElement.focus());
  }

  protected value(key: string): string {
    return this.values()[key] ?? '';
  }

  protected setTrap(event: Event): void {
    this.trap.set((event.target as HTMLInputElement).value);
  }

  protected update(key: string, event: Event): void {
    const value = (event.target as HTMLInputElement).value;
    this.values.update((values) => ({ ...values, [key]: value }));
  }

  protected inputType(field: PublicFormField): string {
    return INPUT_TYPES[field.type] ?? 'text';
  }

  protected autocomplete(field: PublicFormField): string | null {
    return AUTOCOMPLETE[field.type] ?? null;
  }

  protected money(amount: string, currency: string): string {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(Number(amount));
  }

  protected async submit(event: Event, config: PublicConfig): Promise<void> {
    event.preventDefault();
    if (this.sending()) return;
    this.sending.set(true);
    this.problems.set({});
    this.submitError.set(null);
    const { apiUrl, businessId } = this.target();
    try {
      const fields = toApiValues(config.form_fields, this.values());
      this.receipt.set(await this.api.book(apiUrl, businessId, fields, this.trap()));
    } catch (error) {
      const problems = error instanceof ApiError ? error.problems : {};
      const onForm = config.form_fields.some((f) => f.key in problems);
      this.problems.set(problems);
      this.submitError.set(submitMessage(error, onForm));
      // Take a keyboard or screen reader user straight to the first problem.
      afterNextRender(
        () =>
          this.host.nativeElement.shadowRoot
            ?.querySelector<HTMLElement>('[aria-invalid="true"]')
            ?.focus(),
        { injector: this.injector },
      );
    } finally {
      this.sending.set(false);
    }
  }

  private target() {
    return { apiUrl: this.baseUrl(), businessId: this.businessId() };
  }
}

/** Filled-in values only, with number fields sent as numbers. */
export function toApiValues(fields: PublicFormField[], values: Record<string, string>) {
  const result: FieldValues = {};
  for (const field of fields) {
    const value = values[field.key]?.trim();
    if (!value) continue;
    result[field.key] = field.type === 'number' ? Number(value) : value;
  }
  return result;
}

function submitMessage(error: unknown, onForm: boolean): string {
  if (error instanceof ApiError && error.status === 422) {
    // "Highlighted" only when a field is; otherwise say what the API said.
    if (onForm) return 'Please check the highlighted details.';
    const messages = Object.values(error.problems);
    return messages.length ? messages.join(' ') : 'Please check your details.';
  }
  if (error instanceof ApiError && error.status === 409) {
    return 'That time is not available. Please choose another time.';
  }
  if (error instanceof ApiError && error.status === 429) {
    return error.detail ?? 'Too many requests right now. Please try again in a few minutes.';
  }
  return 'Your request could not be sent. Please try again.';
}

function delay(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => {
      clearTimeout(timer);
      reject(signal.reason);
    });
  });
}
