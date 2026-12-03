import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleGroup, MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { RouterLink } from '@angular/router';
import { AuthService } from '../core/auth.service';
import { Driver } from '../drivers/driver';
import { DriversApi } from '../drivers/drivers-api';
import { Booking, ViewState } from './booking';
import { BookingsApi } from './bookings-api';
import { toViewState } from './load-state';

/** The booking's driver: one tap on a name assigns or changes him, and saves at once. */
@Component({
  selector: 'app-driver-assignment',
  imports: [RouterLink, MatButtonModule, MatButtonToggleModule, MatProgressSpinnerModule],
  templateUrl: './driver-assignment.html',
  styleUrl: './driver-assignment.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DriverAssignment {
  private readonly bookingsApi = inject(BookingsApi);
  private readonly businessId = inject(AuthService).owner()!.business_id;

  readonly booking = input.required<Booking>();
  /** The saved booking, after the driver changed. */
  readonly changed = output<Booking>();

  protected readonly drivers = toSignal(
    toViewState(inject(DriversApi).list(this.businessId), 'Could not load your drivers.'),
    { initialValue: { status: 'loading' } as ViewState<Driver[]> },
  );

  /** Active drivers, plus the assigned one if he has since been deactivated. */
  protected readonly options = computed(() => {
    const drivers = this.drivers();
    const assigned = this.booking().driver_id;
    return drivers.status === 'done'
      ? drivers.value.filter((d) => d.active || d.id === assigned)
      : [];
  });

  private readonly group = viewChild(MatButtonToggleGroup);
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly announcement = signal('');

  protected assign(driverId: string | null): void {
    const before = this.booking().driver_id;
    if (this.saving() || driverId === before) return;
    this.saving.set(true);
    this.error.set(null);
    this.bookingsApi.assignDriver(this.businessId, this.booking().id, driverId).subscribe({
      next: (booking) => {
        this.saving.set(false);
        const name = this.options().find((d) => d.id === booking.driver_id)?.name;
        this.announcement.set(name ? `${name} is on this ride.` : 'No driver on this ride.');
        this.changed.emit(booking);
      },
      error: () => {
        this.saving.set(false);
        // The toggle already moved on the tap, and the booking did not change, so move it back.
        const group = this.group();
        if (group) group.value = before;
        this.error.set('Could not save the driver. Check your connection and try again.');
      },
    });
  }
}
