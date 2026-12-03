import { Injectable } from '@angular/core';

/**
 * A line for the booking detail screen, such as "Booked. Confirmation sent."
 * after the booking form saves. In memory like the quick-add note, and cleared
 * when the detail screen closes, so a later visit does not repeat it.
 */
@Injectable({ providedIn: 'root' })
export class BookingNotice {
  private notice: { bookingId: string; text: string } | null = null;

  set(bookingId: string, text: string): void {
    this.notice = { bookingId, text };
  }

  /** The notice for this booking, if there is one. */
  for(bookingId: string): string | null {
    return this.notice?.bookingId === bookingId ? this.notice.text : null;
  }

  clear(): void {
    this.notice = null;
  }
}
