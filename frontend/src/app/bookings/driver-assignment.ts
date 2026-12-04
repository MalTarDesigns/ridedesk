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
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleGroup, MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { RouterLink } from '@angular/router';
import { catchError, distinctUntilChanged, of, switchMap } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { Driver } from '../drivers/driver';
import { DriversApi } from '../drivers/drivers-api';
import { Booking, BookingMessage, ViewState, formatDateTime } from './booking';
import { BookingsApi, MessageChannel } from './bookings-api';
import { toViewState } from './load-state';

const CHANNEL_WORDS: Record<MessageChannel, string> = { sms: 'by text', email: 'by email' };

/** When the ride details last reached a driver, and how. */
interface LastSent {
  driverId: string;
  channel: MessageChannel;
  at: string;
}

/**
 * The booking's driver: one tap on a name assigns or changes him, and saves at once.
 * Once assigned, the owner can send him the ride details by text or email.
 */
@Component({
  selector: 'app-driver-assignment',
  imports: [RouterLink, MatButtonModule, MatButtonToggleModule, MatProgressSpinnerModule],
  templateUrl: './driver-assignment.html',
  styleUrl: './driver-assignment.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DriverAssignment {
  private readonly bookingsApi = inject(BookingsApi);
  private readonly injector = inject(Injector);
  private readonly owner = inject(AuthService).owner()!;
  private readonly businessId = this.owner.business_id;

  readonly booking = input.required<Booking>();
  /** The saved booking, after the driver changed. */
  readonly changed = output<Booking>();

  protected readonly drivers = toSignal(
    toViewState(inject(DriversApi).list(this.businessId), 'Could not load your drivers.'),
    { initialValue: { status: 'loading' } as ViewState<Driver[]> },
  );

  /** What already went out about this booking. If it cannot load, no history is shown. */
  private readonly messages = toSignal(
    toObservable(computed(() => this.booking().id)).pipe(
      distinctUntilChanged(),
      switchMap((id) =>
        this.bookingsApi
          .messages(this.businessId, id)
          .pipe(catchError(() => of<BookingMessage[]>([]))),
      ),
    ),
    { initialValue: [] as BookingMessage[] },
  );

  /** Active drivers, plus the assigned one if he has since been deactivated. */
  protected readonly options = computed(() => {
    const drivers = this.drivers();
    const assigned = this.booking().driver_id;
    return drivers.status === 'done'
      ? drivers.value.filter((d) => d.active || d.id === assigned)
      : [];
  });

  /** The assigned driver, from the list, for his name and contact details. */
  protected readonly assigned = computed(
    () => this.options().find((d) => d.id === this.booking().driver_id) ?? null,
  );

  /** The API sends details only for a requested or confirmed ride still to come. */
  protected readonly comingUp = computed(() => {
    const booking = this.booking();
    const live = booking.status === 'requested' || booking.status === 'confirmed';
    return live && new Date(booking.pickup_at).getTime() > Date.now();
  });

  /** A send made on this screen, which the loaded messages do not include yet. */
  private readonly sentHere = signal<LastSent | null>(null);

  /** The last time the details reached the assigned driver, at his current phone or email. */
  protected readonly lastSent = computed(() => {
    const driver = this.assigned();
    if (!driver) return null;
    const here = this.sentHere();
    if (here?.driverId === driver.id) return this.describe(here);
    const found = this.messages().find(
      (m) =>
        m.recipient_kind === 'driver' &&
        m.status === 'sent' &&
        m.sent_at !== null &&
        m.recipient === (m.channel === 'sms' ? driver.phone : driver.email),
    );
    return found
      ? this.describe({ driverId: driver.id, channel: found.channel, at: found.sent_at! })
      : null;
  });

  private readonly group = viewChild(MatButtonToggleGroup);
  private readonly sendAgainButton = viewChild('sendAgain', { read: ElementRef });
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly announcement = signal('');
  /** The channel being sent on, while the request is out. */
  protected readonly sending = signal<MessageChannel | null>(null);
  /** The channel waiting for the owner to confirm a repeat send. */
  protected readonly confirming = signal<MessageChannel | null>(null);
  /** The outcome of the last send, shown under the buttons. */
  protected readonly sendResult = signal<{ sent: boolean; text: string } | null>(null);

  protected readonly channelWords = CHANNEL_WORDS;

  protected assign(driverId: string | null): void {
    const booking = this.booking();
    const before = booking.driver_id;
    if (this.saving() || driverId === before) return;
    this.saving.set(true);
    this.error.set(null);
    this.sendResult.set(null);
    this.confirming.set(null);
    this.bookingsApi.assignDriver(this.businessId, booking.id, driverId).subscribe({
      next: (saved) => {
        this.saving.set(false);
        // The owner may have moved on to another booking while this was saving:
        // drop the answer, and show that booking's own driver on the toggles.
        if (saved.id !== this.booking().id) {
          this.showOnToggles(this.booking().driver_id);
          return;
        }
        const name = this.options().find((d) => d.id === saved.driver_id)?.name;
        this.announcement.set(name ? `${name} is on this ride.` : 'No driver on this ride.');
        this.changed.emit(saved);
      },
      error: () => {
        this.saving.set(false);
        if (booking.id !== this.booking().id) {
          this.showOnToggles(this.booking().driver_id);
          return;
        }
        // The toggle already moved on the tap, and the booking did not change, so move it back.
        this.showOnToggles(before);
        this.error.set('Could not save the driver. Check your connection and try again.');
      },
    });
  }

  /** Sends at once the first time; when the details already went out, asks first. */
  protected requestSend(channel: MessageChannel): void {
    if (this.sending()) return;
    if (!this.lastSent()) {
      this.sendDetails(channel);
      return;
    }
    this.confirming.set(channel);
    afterNextRender(() => this.sendAgainButton()?.nativeElement.focus(), {
      injector: this.injector,
    });
  }

  protected confirmSend(): void {
    const channel = this.confirming();
    this.confirming.set(null);
    if (channel) this.sendDetails(channel);
  }

  protected cancelSend(): void {
    this.confirming.set(null);
  }

  private sendDetails(channel: MessageChannel): void {
    const driver = this.assigned();
    const booking = this.booking();
    if (!driver || this.sending()) return;
    this.sending.set(channel);
    this.sendResult.set(null);
    this.bookingsApi.sendDriverDetails(this.businessId, booking.id, channel).subscribe({
      next: ({ sent, problem }) => {
        this.sending.set(null);
        if (booking.id !== this.booking().id) return;
        if (sent) {
          this.sentHere.set({ driverId: driver.id, channel, at: new Date().toISOString() });
        }
        this.sendResult.set(
          sent
            ? { sent, text: `Ride details sent to ${driver.name} ${CHANNEL_WORDS[channel]}.` }
            : { sent, text: `Not sent. ${problem ?? 'The send failed.'}` },
        );
      },
      error: () => {
        this.sending.set(null);
        this.sendResult.set({
          sent: false,
          text: 'Could not reach RideDesk. Check your connection and try again.',
        });
      },
    });
  }

  /** The toggles move on a tap by themselves, so a save that does not land must move them back. */
  private showOnToggles(driverId: string | null): void {
    const group = this.group();
    if (group) group.value = driverId;
  }

  private describe(sent: LastSent): string {
    const when = formatDateTime(sent.at, this.owner.timezone);
    return `Last sent ${when} ${CHANNEL_WORDS[sent.channel]}.`;
  }
}
