import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { AuthService } from '../core/auth.service';
import { OWNER } from './fixtures';

/** A logged-in owner, the real API client over a fake backend, and a router. */
export function dashboardProviders() {
  return [
    provideRouter([]),
    provideHttpClient(),
    provideHttpClientTesting(),
    { provide: AuthService, useValue: { owner: signal(OWNER).asReadonly() } },
  ];
}
