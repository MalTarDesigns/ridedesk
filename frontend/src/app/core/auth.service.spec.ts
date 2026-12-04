import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { OWNER } from '../testing/fixtures';
import { AuthService } from './auth.service';

describe('AuthService', () => {
  let auth: AuthService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    auth = TestBed.inject(AuthService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('logs in, then reads the owner from /me', async () => {
    const result = firstValueFrom(auth.login('owner@example.com', 'secret'));

    const login = http.expectOne('/v1/auth/login');
    expect(login.request.method).toBe('POST');
    expect(login.request.body).toEqual({ email: 'owner@example.com', password: 'secret' });
    login.flush(null, { status: 204, statusText: 'No Content' });
    http.expectOne('/v1/auth/me').flush(OWNER);

    expect(await result).toEqual(OWNER);
    expect(auth.owner()).toEqual(OWNER);
  });

  it('fails the login on a 401 and keeps no owner', async () => {
    const result = firstValueFrom(auth.login('owner@example.com', 'wrong'));
    http.expectOne('/v1/auth/login').flush(null, { status: 401, statusText: 'Unauthorized' });

    await expect(result).rejects.toMatchObject({ status: 401 });
    expect(auth.owner()).toBeNull();
  });

  it('restores nothing when there is no session', async () => {
    const result = firstValueFrom(auth.restore());
    http.expectOne('/v1/auth/me').flush(null, { status: 401, statusText: 'Unauthorized' });

    expect(await result).toBeNull();
  });

  it('passes on errors other than 401, so a server outage is not mistaken for a logout', async () => {
    const result = firstValueFrom(auth.restore());
    http.expectOne('/v1/auth/me').flush(null, { status: 503, statusText: 'Unavailable' });

    await expect(result).rejects.toMatchObject({ status: 503 });
    expect(auth.owner()).toBeNull();
  });

  it('restores from memory without asking the API again', async () => {
    const first = firstValueFrom(auth.restore());
    http.expectOne('/v1/auth/me').flush(OWNER);
    await first;

    expect(await firstValueFrom(auth.restore())).toEqual(OWNER);
  });

  it('forgets the owner on logout, even when the call fails', async () => {
    const restored = firstValueFrom(auth.restore());
    http.expectOne('/v1/auth/me').flush(OWNER);
    await restored;

    const done = firstValueFrom(auth.logout());
    http.expectOne('/v1/auth/logout').flush(null, { status: 500, statusText: 'Server Error' });
    await done;

    expect(auth.owner()).toBeNull();
  });
});
