import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { Router } from '@angular/router';
import { safeNext } from './safe-next';

/** Shown when the API cannot be reached at start-up, instead of a login screen. */
@Component({
  selector: 'app-unavailable-page',
  imports: [MatButtonModule],
  template: `
    <main class="page">
      <div class="rd-notice" role="alert">
        <h1>Could not reach RideDesk</h1>
        <p>Check your connection. Your bookings are safe; try again in a moment.</p>
        <button mat-flat-button type="button" (click)="retry()">Try again</button>
      </div>
    </main>
  `,
  styles: `
    .page {
      max-width: var(--rd-form-max-width);
      margin-inline: auto;
      padding: var(--rd-space-6) var(--rd-space-4);
    }

    h1 {
      margin-bottom: var(--rd-space-2);
      color: var(--rd-color-text);
      font-size: var(--rd-font-size-lg);
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class UnavailablePage {
  private readonly router = inject(Router);

  /** The page the owner was opening, from the ?next= query parameter. */
  readonly next = input<string>();

  protected retry(): void {
    void this.router.navigateByUrl(safeNext(this.next()));
  }
}
