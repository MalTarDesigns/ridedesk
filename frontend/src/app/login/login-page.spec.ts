import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { Observable, Subject, of, throwError } from 'rxjs';
import { AuthService, Owner } from '../core/auth.service';
import { OWNER } from '../testing/fixtures';
import { LoginPage } from './login-page';

describe('LoginPage', () => {
  const login = vi.fn<(email: string, password: string) => Observable<Owner>>();
  let navigate: ReturnType<typeof vi.spyOn>;

  async function render(next?: string) {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: AuthService, useValue: { login } }],
    });
    navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(LoginPage);
    if (next) fixture.componentRef.setInput('next', next);
    await fixture.whenStable();
    return fixture;
  }

  function fill(el: HTMLElement, email: string, password: string) {
    const [emailInput, passwordInput] = Array.from(el.querySelectorAll('input'));
    emailInput.value = email;
    emailInput.dispatchEvent(new Event('input'));
    passwordInput.value = password;
    passwordInput.dispatchEvent(new Event('input'));
  }

  async function submit(fixture: Awaited<ReturnType<typeof render>>) {
    fixture.nativeElement.querySelector('button[type="submit"]').click();
    await fixture.whenStable();
  }

  beforeEach(() => login.mockReset());

  it('logs in and opens the bookings', async () => {
    login.mockReturnValue(of(OWNER));
    const fixture = await render();
    fill(fixture.nativeElement, 'owner@example.com', 'secret');
    await submit(fixture);

    expect(login).toHaveBeenCalledWith('owner@example.com', 'secret');
    expect(navigate).toHaveBeenCalledWith('/bookings');
  });

  it('goes back to the page the owner was sent away from', async () => {
    login.mockReturnValue(of(OWNER));
    const fixture = await render('/bookings/k-1');
    fill(fixture.nativeElement, 'owner@example.com', 'secret');
    await submit(fixture);

    expect(navigate).toHaveBeenCalledWith('/bookings/k-1');
  });

  it('ignores a next link that leaves the app', async () => {
    login.mockReturnValue(of(OWNER));
    const fixture = await render('//evil.example.com');
    fill(fixture.nativeElement, 'owner@example.com', 'secret');
    await submit(fixture);

    expect(navigate).toHaveBeenCalledWith('/bookings');
  });

  it('says the details do not match, without saying which one', async () => {
    login.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 401 })));
    const fixture = await render();
    fill(fixture.nativeElement, 'owner@example.com', 'wrong');
    await submit(fixture);

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'That email and password do not match an account.',
    );
    expect(navigate).not.toHaveBeenCalled();
  });

  it('asks the owner to wait after too many attempts', async () => {
    login.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 429 })));
    const fixture = await render();
    fill(fixture.nativeElement, 'owner@example.com', 'wrong');
    await submit(fixture);

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Too many attempts. Wait a few minutes, then try again.',
    );
  });

  it('checks the fields before calling the API', async () => {
    const fixture = await render();
    fill(fixture.nativeElement, 'not-an-email', '');
    await submit(fixture);

    expect(login).not.toHaveBeenCalled();
    expect(fixture.nativeElement.textContent).toContain('Enter an email like');
    expect(fixture.nativeElement.textContent).toContain('Enter your password.');
  });

  it('blocks a second submit while the first is running', async () => {
    login.mockReturnValue(new Subject<Owner>());
    const fixture = await render();
    fill(fixture.nativeElement, 'owner@example.com', 'secret');
    await submit(fixture);
    await submit(fixture);

    expect(login).toHaveBeenCalledTimes(1);
    expect(fixture.nativeElement.querySelector('button[type="submit"]').disabled).toBe(true);
  });
});
