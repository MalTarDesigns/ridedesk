import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Component } from '@angular/core';
import { of } from 'rxjs';
import { OWNER } from '../testing/fixtures';
import { authGuard } from './auth.guard';
import { AuthService, Owner } from './auth.service';

@Component({ template: 'private page' })
class PrivatePage {}

@Component({ template: 'login page' })
class LoginStub {}

function setUp(owner: Owner | null) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([
        { path: 'login', component: LoginStub },
        { path: 'bookings', component: PrivatePage, canActivate: [authGuard] },
      ]),
      { provide: AuthService, useValue: { restore: () => of(owner) } },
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
});
