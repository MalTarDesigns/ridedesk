import { HttpClient, HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Observable, catchError, map, of, switchMap, tap, throwError } from 'rxjs';

export interface Owner {
  email: string;
  business_id: string;
  business_name: string;
  timezone: string;
}

/**
 * The logged-in owner, as a signal.
 *
 * The session lives in an HttpOnly cookie the API sets, so this service never
 * sees a token. Trade-off: a token in localStorage would survive without a
 * server round trip, but any injected script could read it. Scripts cannot
 * read the cookie, so the cost is one `/me` call when the app starts.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly http = inject(HttpClient);
  private readonly ownerState = signal<Owner | null>(null);

  readonly owner = this.ownerState.asReadonly();

  login(email: string, password: string): Observable<Owner> {
    // Login answers 204 with the cookie, then /me says which business it is.
    return this.http
      .post<void>('/v1/auth/login', { email, password })
      .pipe(switchMap(() => this.loadOwner()));
  }

  /**
   * The owner from the session cookie, or null when there is no valid session.
   * Only a 401 means "not logged in". Any other failure is passed on, so an
   * outage shows a retry instead of a login screen that would not work either.
   */
  restore(): Observable<Owner | null> {
    const known = this.ownerState();
    if (known) return of(known);
    return this.loadOwner().pipe(
      catchError((error: unknown) =>
        error instanceof HttpErrorResponse && error.status === HttpStatusCode.Unauthorized
          ? of(null)
          : throwError(() => error),
      ),
    );
  }

  logout(): Observable<void> {
    return this.http.post<void>('/v1/auth/logout', {}).pipe(
      catchError(() => of(undefined)),
      tap(() => this.clear()),
      map(() => undefined),
    );
  }

  /** Forget the owner locally, for example after the API answers 401. */
  clear(): void {
    this.ownerState.set(null);
  }

  private loadOwner(): Observable<Owner> {
    return this.http.get<Owner>('/v1/auth/me').pipe(tap((owner) => this.ownerState.set(owner)));
  }
}
