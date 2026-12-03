import { Injectable } from '@angular/core';

/**
 * Hands the quick-add note from the dashboard home to the booking form.
 *
 * Kept in memory rather than in the URL, so a customer's name and phone number
 * never land in browser history. The cost: a reload of the form forgets the
 * note, and the owner gets the plain form.
 */
@Injectable({ providedIn: 'root' })
export class QuickAddNote {
  private note: string | null = null;

  set(text: string): void {
    this.note = text;
  }

  /** The note, once: reading it clears it, so a later "New booking" starts blank. */
  take(): string | null {
    const note = this.note;
    this.note = null;
    return note;
  }
}
