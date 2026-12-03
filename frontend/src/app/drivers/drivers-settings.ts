import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  inject,
  linkedSignal,
  signal,
  viewChild,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { Observable, switchMap } from 'rxjs';
import { ViewState } from '../bookings/booking';
import { toViewState } from '../bookings/load-state';
import { AuthService } from '../core/auth.service';
import { Driver, DriverInput, MAX_EMAIL, PHONE_PATTERN, sortDrivers } from './driver';
import { DriversApi } from './drivers-api';

type FormKey = 'name' | 'phone' | 'email';

/** Settings, Drivers: add, edit, deactivate and reactivate. Drivers are never deleted. */
@Component({
  selector: 'app-drivers-settings',
  imports: [
    NgTemplateOutlet,
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule,
    RouterLink,
  ],
  templateUrl: './drivers-settings.html',
  styleUrl: './drivers-settings.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DriversSettings {
  private readonly api = inject(DriversApi);
  private readonly injector = inject(Injector);
  private readonly businessId = inject(AuthService).owner()!.business_id;

  private readonly reload = signal(0);
  private readonly loaded = toSignal(
    toObservable(this.reload).pipe(
      switchMap(() =>
        toViewState(this.api.list(this.businessId), 'Could not load your drivers. Try again.'),
      ),
    ),
    { initialValue: { status: 'loading' } as ViewState<Driver[]> },
  );
  /** The loaded list, patched in place after each save so it does not flash a spinner. */
  protected readonly state = linkedSignal(() => this.loaded());

  /** The driver being edited, `'new'` while adding one, or null when the form is closed. */
  protected readonly editing = signal<Driver | 'new' | null>(null);
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  /** Read out by screen readers after a change, since the list updates in place. */
  protected readonly announcement = signal('');
  /** After a deactivation, the upcoming rides he is still on and need someone else. */
  protected readonly reassign = signal<{ name: string; rides: number } | null>(null);

  protected readonly form = inject(NonNullableFormBuilder).group({
    name: ['', [Validators.required, Validators.maxLength(120)]],
    phone: ['', [Validators.required, Validators.pattern(PHONE_PATTERN)]],
    email: ['', [Validators.email, Validators.maxLength(MAX_EMAIL)]],
  });

  private readonly nameInput = viewChild('nameInput', { read: ElementRef<HTMLInputElement> });
  private readonly addButton = viewChild('addButton', { read: ElementRef<HTMLButtonElement> });

  protected retry(): void {
    this.reload.update((n) => n + 1);
  }

  protected startAdd(): void {
    this.form.reset();
    this.open('new');
  }

  protected startEdit(driver: Driver): void {
    this.form.reset({ name: driver.name, phone: driver.phone, email: driver.email ?? '' });
    this.open(driver);
  }

  protected cancel(): void {
    this.close();
  }

  protected save(): void {
    const editing = this.editing();
    if (editing === null || this.saving()) return;
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const { name, phone, email } = this.form.getRawValue();
    const input: DriverInput = {
      name: name.trim(),
      phone: phone.trim(),
      email: email.trim() || null,
      active: editing === 'new' ? true : editing.active,
    };
    const request =
      editing === 'new'
        ? this.api.add(this.businessId, input)
        : this.api.update(this.businessId, editing.id, input);
    this.send(request, (driver) => {
      this.close();
      this.announcement.set(`Saved ${driver.name}.`);
    });
  }

  protected setActive(driver: Driver, active: boolean): void {
    if (this.saving()) return;
    const { id, ...input } = driver;
    this.send(this.api.update(this.businessId, id, { ...input, active }), (saved) => {
      const rides = active ? 0 : saved.upcoming_rides;
      this.announcement.set(
        `${saved.name} is ${active ? 'active again' : 'deactivated'}.` +
          (rides ? ` He is still on ${rides} upcoming rides.` : ''),
      );
      this.reassign.set(rides ? { name: saved.name, rides } : null);
    });
  }

  private send<T extends Driver>(request: Observable<T>, done: (driver: T) => void): void {
    this.saving.set(true);
    this.error.set(null);
    this.reassign.set(null);
    request.subscribe({
      next: (driver) => {
        this.saving.set(false);
        this.state.update((state) =>
          state.status === 'done'
            ? {
                status: 'done',
                value: sortDrivers([...state.value.filter((d) => d.id !== driver.id), driver]),
              }
            : state,
        );
        done(driver);
      },
      error: (error: unknown) => {
        this.saving.set(false);
        if (!this.showFieldErrors(error)) {
          this.error.set('Could not save. Check your connection and try again.');
        }
      },
    });
  }

  /** Puts the API's 422 messages on the fields they name. True when it found any. */
  private showFieldErrors(error: unknown): boolean {
    if (
      !(error instanceof HttpErrorResponse) ||
      error.status !== HttpStatusCode.UnprocessableEntity ||
      !Array.isArray(error.error?.detail)
    ) {
      return false;
    }
    let shown = false;
    for (const problem of error.error.detail as { loc: string[]; msg: string }[]) {
      const control = this.form.controls[problem.loc.at(-1) as FormKey];
      if (control) {
        control.setErrors({ server: problem.msg });
        control.markAsTouched();
        shown = true;
      }
    }
    return shown;
  }

  private open(editing: Driver | 'new'): void {
    this.error.set(null);
    this.editing.set(editing);
    afterNextRender(() => this.nameInput()?.nativeElement.focus(), { injector: this.injector });
  }

  private close(): void {
    this.editing.set(null);
    afterNextRender(() => this.addButton()?.nativeElement.focus(), { injector: this.injector });
  }
}
