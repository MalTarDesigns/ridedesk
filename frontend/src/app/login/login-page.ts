import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { Router } from '@angular/router';
import { AuthService } from '../core/auth.service';
import { safeNext } from '../core/safe-next';

@Component({
  selector: 'app-login-page',
  imports: [
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule,
  ],
  templateUrl: './login-page.html',
  styleUrl: './login-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LoginPage {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  /** Where to go after logging in, from the ?next= query parameter. */
  readonly next = input<string>();

  protected readonly form = inject(NonNullableFormBuilder).group({
    email: ['', [Validators.required, Validators.email]],
    password: ['', Validators.required],
  });
  protected readonly submitting = signal(false);
  protected readonly error = signal<string | null>(null);

  protected submit(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    // The disabled button already blocks a double tap; this also covers Enter.
    if (this.submitting()) return;
    this.submitting.set(true);
    this.error.set(null);
    const { email, password } = this.form.getRawValue();
    this.auth.login(email, password).subscribe({
      next: () => void this.router.navigateByUrl(this.safeNext()),
      error: (error: unknown) => {
        this.submitting.set(false);
        this.error.set(loginError(error));
      },
    });
  }

  private safeNext(): string {
    return safeNext(this.next());
  }
}

function loginError(error: unknown): string {
  const status = error instanceof HttpErrorResponse ? error.status : 0;
  if (status === HttpStatusCode.Unauthorized) {
    return 'That email and password do not match an account.';
  }
  if (status === HttpStatusCode.TooManyRequests) {
    return 'Too many attempts. Wait a few minutes, then try again.';
  }
  return 'Could not reach RideDesk. Check your connection and try again.';
}
