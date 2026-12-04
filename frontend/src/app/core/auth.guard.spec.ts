import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Component } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable, of, throwError } from 'rxjs';
import { OWNER } from '../testing/fixtures';
import { authGuard } from './auth.guard';
import { AuthService, Owner } from './auth.service';

@Component({ template: 'private page' })
class PrivatePage {}

@Component({ template: 'login page' })
class LoginStub {}

@Component({ template: 'unavailable page' })
class UnavailableStub {}

function setUp(owner: Owner | null | Observable<never>) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([
        { path: 'login', component: LoginStub },
        { path: 'unavailable', component: UnavailableStub },
        { path: 'bookings', component: PrivatePage, canActivate: [authGuard] },
      ]),
      {
        provide: AuthService,
        useValue: { restore: () => (owner instanceof Observable ? owner : of(owner)) },
      },
    ],
  });
}

describe('authGuard', () => {
  it('lets a logged-in owner through', async () => {
    setUp(OWNER);
    const harness = await RouterTestingHarness.create('/bookings');

    expect(harness.routeNativeElement?.textContent).toContain('private page');
  });

  it('sends a visitor to login, remembering where they were going', async () => {
    setUp(null);
    const harness = await RouterTestingHarness.create('/bookings');

    expect(TestBed.inject(Router).url).toBe('/login?next=%2Fbookings');
    expect(harness.routeNativeElement?.textContent).toContain('login page');
  });

  it('offers a retry instead of the login screen when the API cannot be reached', async () => {
    setUp(throwError(() => new HttpErrorResponse({ status: 0 })));
    const harness = await RouterTestingHarness.create('/bookings');

    expect(TestBed.inject(Router).url).toBe('/unavailable?next=%2Fbookings');
    expect(harness.routeNativeElement?.textContent).toContain('unavailable page');
  });
});
