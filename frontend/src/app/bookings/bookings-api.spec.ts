import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { aBooking } from '../testing/fixtures';
import { BOOKINGS_LIMIT, BookingsApi } from './bookings-api';

describe('BookingsApi', () => {
  let api: BookingsApi;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(BookingsApi);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('lists a business’s bookings within a range', async () => {
    const result = firstValueFrom(
      api.list('b-1', {
        start: new Date('2026-12-01T00:00:00Z'),
        end: new Date('2027-01-01T00:00:00Z'),
      }),
    );

    const request = http.expectOne((r) => r.url === '/v1/businesses/b-1/bookings');
    expect(request.request.params.get('start')).toBe('2026-12-01T00:00:00.000Z');
    expect(request.request.params.get('end')).toBe('2027-01-01T00:00:00.000Z');
    expect(request.request.params.get('limit')).toBe(String(BOOKINGS_LIMIT));
    request.flush([aBooking()]);

    expect(await result).toEqual([aBooking()]);
  });

  it('sends only the limit when no range is given', () => {
    api.list('b-1').subscribe();

    const request = http.expectOne((r) => r.url === '/v1/businesses/b-1/bookings');
    expect(request.request.params.keys()).toEqual(['limit']);
    request.flush([]);
  });

  it('gets one booking', async () => {
    const result = firstValueFrom(api.get('b-1', 'k-1'));
    http.expectOne('/v1/businesses/b-1/bookings/k-1').flush(aBooking());

    expect((await result).id).toBe('k-1');
  });

  it('saves a phone booking with the owner price and the confirmation choice', async () => {
    const result = firstValueFrom(
      api.createPhoneBooking('b-1', {
        fields: { name: 'Ada' },
        price: '160.00',
        send_confirmation: true,
      }),
    );
    const request = http.expectOne('/v1/businesses/b-1/bookings');
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({
      source: 'phone',
      fields: { name: 'Ada' },
      price: '160.00',
      send_confirmation: true,
    });
    request.flush(aBooking({ source: 'phone', status: 'confirmed' }));

    expect((await result).status).toBe('confirmed');
  });

  it('asks for unassigned rides only when told to', () => {
    api.list('b-1', { unassigned: true }).subscribe();

    const request = http.expectOne((r) => r.url === '/v1/businesses/b-1/bookings');
    expect(request.request.params.get('unassigned')).toBe('true');
    request.flush([]);
  });

  it('assigns a driver, and sends null to take him off', async () => {
    const result = firstValueFrom(api.assignDriver('b-1', 'k-1', 'd-1'));
    const assign = http.expectOne({ method: 'PUT', url: '/v1/businesses/b-1/bookings/k-1/driver' });
    expect(assign.request.body).toEqual({ driver_id: 'd-1' });
    assign.flush(aBooking({ driver_id: 'd-1' }));
    expect((await result).driver_id).toBe('d-1');

    api.assignDriver('b-1', 'k-1', null).subscribe();
    expect(http.expectOne('/v1/businesses/b-1/bookings/k-1/driver').request.body).toEqual({
      driver_id: null,
    });
  });

  it('asks the API to send the driver the ride details on a channel', async () => {
    const result = firstValueFrom(api.sendDriverDetails('b-1', 'k-1', 'sms'));
    const request = http.expectOne({
      method: 'POST',
      url: '/v1/businesses/b-1/bookings/k-1/driver/details',
    });
    expect(request.request.body).toEqual({ channel: 'sms' });
    request.flush({ sent: true, problem: null });

    expect(await result).toEqual({ sent: true, problem: null });
  });

  it('lists what went out about a booking', async () => {
    const result = firstValueFrom(api.messages('b-1', 'k-1'));
    http.expectOne({ method: 'GET', url: '/v1/businesses/b-1/bookings/k-1/messages' }).flush([]);

    expect(await result).toEqual([]);
  });
});
