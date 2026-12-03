import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';
import { MicButton } from './mic-button';
import { QuickAddNote } from './quick-add-note';

/**
 * The fastest way in for a phone booking: type or dictate it, then review the
 * form the note fills in. "Enter by hand" opens the same form empty.
 */
@Component({
  selector: 'app-quick-add',
  imports: [
    ReactiveFormsModule,
    RouterLink,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MicButton,
  ],
  templateUrl: './quick-add.html',
  styleUrl: './quick-add.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class QuickAdd {
  private readonly note = inject(QuickAddNote);
  private readonly router = inject(Router);

  protected readonly text = new FormControl('', {
    nonNullable: true,
    validators: [Validators.required, Validators.maxLength(2000), Validators.pattern(/\S/)],
  });

  protected submit(event: Event): void {
    event.preventDefault();
    if (this.text.invalid) {
      this.text.markAsTouched();
      return;
    }
    this.note.set(this.text.value.trim());
    void this.router.navigateByUrl('/bookings/new');
  }

  /** A dictated phrase goes on the end of whatever is already typed. */
  protected append(phrase: string): void {
    const current = this.text.value.trimEnd();
    this.text.setValue(current ? `${current} ${phrase}` : phrase);
  }
}
