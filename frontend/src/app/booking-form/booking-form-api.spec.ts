import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { BookingFormApi } from './booking-form-api';

describe('BookingFormApi', () => {
  let api: BookingFormApi;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(BookingFormApi);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('gets the business form config', async () => {
    const result = firstValueFrom(api.form('b-1'));
    http.expectOne('/v1/businesses/b-1/booking-form').flush({ currency: 'USD', fields: [] });

    expect(await result).toEqual({ currency: 'USD', fields: [] });
  });

  it('sends the note to the parse endpoint', () => {
    api.parse('b-1', 'JFK Fri 9pm').subscribe();

    const request = http.expectOne('/v1/businesses/b-1/intake/parse');
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({ text: 'JFK Fri 9pm' });
    request.flush({ fields: {}, missing: [], unclear: [], fallback: true });
  });

  it('asks for a preview with the trip details', () => {
    api.preview('b-1', { pickup_at: '2026-12-05T10:00', vehicle_class: 'suv' }).subscribe();

    const request = http.expectOne('/v1/businesses/b-1/bookings/preview');
    expect(request.request.body).toEqual({ pickup_at: '2026-12-05T10:00', vehicle_class: 'suv' });
    request.flush({ quote: null, missing: [], problem: null, available: true });
  });
});
