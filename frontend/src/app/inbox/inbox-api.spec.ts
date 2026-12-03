import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { aBooking } from '../testing/fixtures';
import { anInbox } from '../testing/inbox-fixtures';
import { InboxApi } from './inbox-api';

describe('InboxApi', () => {
  let api: InboxApi;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(InboxApi);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('loads the inbox for a business', async () => {
    const result = firstValueFrom(api.list('b-1'));

    http.expectOne({ method: 'GET', url: '/v1/businesses/b-1/inbox' }).flush(anInbox());

    expect(await result).toEqual(anInbox());
  });

  it('approves a request as sent', () => {
    api.approve('b-1', 'k-1').subscribe();

    const request = http.expectOne('/v1/businesses/b-1/bookings/k-1/approve');
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({});
    request.flush(aBooking({ status: 'confirmed' }));
  });

  it('approves a request with the owner’s edits', () => {
    api.approve('b-1', 'k-1', { name: 'Ada', passengers: 3 }).subscribe();

    const request = http.expectOne('/v1/businesses/b-1/bookings/k-1/approve');
    expect(request.request.body).toEqual({ fields: { name: 'Ada', passengers: 3 } });
    request.flush(aBooking({ status: 'confirmed' }));
  });

  it('declines a request', () => {
    api.decline('b-1', 'k-1').subscribe();

    const request = http.expectOne('/v1/businesses/b-1/bookings/k-1/decline');
    expect(request.request.method).toBe('POST');
    request.flush(aBooking({ status: 'declined' }));
  });
});
