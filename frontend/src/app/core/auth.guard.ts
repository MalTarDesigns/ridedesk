import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { map } from 'rxjs';
import { AuthService } from './auth.service';

/**
 * Sends a visitor without a session to the login screen. This is for the user
 * experience only: the API checks the session cookie on every request.
 */
export const authGuard: CanActivateFn = (_route, state) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return auth
    .restore()
    .pipe(
      map(
        (owner) =>
          owner !== null || router.createUrlTree(['/login'], { queryParams: { next: state.url } }),
      ),
    );
};
