import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { authInterceptor } from './auth.interceptor';
import { AuthService } from './auth.service';

describe('authInterceptor', () => {
  let http: HttpTestingController;
  let client: HttpClient;
  let navigate: ReturnType<typeof vi.spyOn>;
  const clear = vi.fn();

  beforeEach(() => {
    clear.mockReset();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        { provide: AuthService, useValue: { clear } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    client = TestBed.inject(HttpClient);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  });

  afterEach(() => http.verify());

  it('sends the owner to login when a session runs out mid-use', async () => {
    const call = firstValueFrom(client.get('/v1/businesses/b-1/bookings'));
    http
      .expectOne('/v1/businesses/b-1/bookings')
      .flush(null, { status: 401, statusText: 'Unauthorized' });

    await expect(call).rejects.toMatchObject({ status: 401 });
    expect(clear).toHaveBeenCalled();
    expect(navigate).toHaveBeenCalledWith(['/login'], { queryParams: { next: '/' } });
  });

  it('leaves a wrong password to the login form', async () => {
    const call = firstValueFrom(client.post('/v1/auth/login', {}));
    http.expectOne('/v1/auth/login').flush(null, { status: 401, statusText: 'Unauthorized' });

    await expect(call).rejects.toMatchObject({ status: 401 });
    expect(navigate).not.toHaveBeenCalled();
  });

  it('passes other errors through untouched', async () => {
    const call = firstValueFrom(client.get('/v1/businesses/b-1/bookings'));
    http.expectOne('/v1/businesses/b-1/bookings').flush(null, { status: 500, statusText: 'Error' });

    await expect(call).rejects.toMatchObject({ status: 500 });
    expect(clear).not.toHaveBeenCalled();
  });
});
