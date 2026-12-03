import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { catchError, map, of } from 'rxjs';
import { AuthService } from './auth.service';

/**
 * Sends a visitor without a session to the login screen, and to a retry screen
 * when the API cannot be reached. This is for the user experience only: the
 * API checks the session cookie on every request.
 */
export const authGuard: CanActivateFn = (_route, state) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  const next = { queryParams: { next: state.url } };
  return auth.restore().pipe(
    map((owner) => owner !== null || router.createUrlTree(['/login'], next)),
    catchError(() => of(router.createUrlTree(['/unavailable'], next))),
  );
};
